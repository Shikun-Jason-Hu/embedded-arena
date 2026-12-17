"""SCPI over TCP and shared definite-length binary block framing."""

import socket
from collections.abc import Callable
from contextlib import suppress


class SCPIError(RuntimeError):
    """A SCPI connection, transfer, or response failed."""


class _SCPIConnection:
    preferred_block_bytes: int | None = None

    def __init__(
        self, host: str, port: int, timeout: float,
        socket_factory: Callable[..., socket.socket],
    ) -> None:
        self._address = (host, port)
        self._timeout = timeout
        self._socket_factory = socket_factory
        self._socket = None
        self._reader = None

    def connect(self) -> None:
        if self._socket is not None:
            return
        try:
            self._socket = self._socket_factory(self._address, self._timeout)
            self._reader = self._socket.makefile("rb")
        except OSError as exc:
            self._discard()
            raise SCPIError(f"Could not connect to {self._address}: {exc}") from exc

    def close(self) -> None:
        reader, self._reader = self._reader, None
        sock, self._socket = self._socket, None
        try:
            try:
                if reader is not None:
                    reader.close()
            finally:
                if sock is not None:
                    sock.close()
        except OSError as exc:
            raise SCPIError(f"Could not close SCPI connection: {exc}") from exc

    def _discard(self) -> None:
        with suppress(SCPIError):
            self.close()

    def write(self, command: str) -> None:
        if self._socket is None:
            raise SCPIError("Call connect() before sending SCPI commands")
        try:
            self._socket.sendall(command.encode("ascii") + b"\n")
        except OSError as exc:
            self._discard()
            raise SCPIError(f"Could not send {command}: {exc}") from exc

    def _read_exact(self, size: int) -> bytes:
        data = self._reader.read(size)
        if len(data) != size:
            raise SCPIError("Unexpected end of SCPI response")
        return data

    def _response_start(self) -> bytes:
        first = self._read_exact(1)
        # Binary replies can have two LF terminators. Skip them only outside the payload.
        while first in (b"\n", b"\r"):
            first = self._read_exact(1)
        return first

    def query(self, command: str) -> str:
        self.write(command)
        try:
            first = self._response_start()
            tail = self._reader.readline(4096)
            if not tail.endswith(b"\n"):
                raise SCPIError("Unterminated SCPI text response")
            return (first + tail).decode("ascii").strip()
        except (OSError, UnicodeError, SCPIError) as exc:
            self._discard()
            raise SCPIError(f"Could not read response to {command}: {exc}") from exc

    def query_block(self, command: str, max_bytes: int) -> bytes:
        self.write(command)
        try:
            return _read_block(self._read_exact, self._response_start(), max_bytes)
        except (OSError, SCPIError) as exc:
            self._discard()
            raise SCPIError(f"Could not read response to {command}: {exc}") from exc


def _read_block(read_exact: Callable[[int], bytes], first: bytes, max_bytes: int) -> bytes:
    """Read a definite-length SCPI payload, rejecting sizes above max_bytes."""
    marker = first
    # Some firmware prefixes the block with an ASCII response header.
    for _ in range(128):
        if marker == b"#":
            break
        if not b" " <= marker <= b"~":
            raise SCPIError("Invalid SCPI binary block prefix")
        marker = read_exact(1)
    else:
        raise SCPIError("Missing SCPI binary block marker")
    # In #<n><length>, n counts the decimal digits used to encode the byte length.
    digits = read_exact(1)
    if not b"1" <= digits <= b"9":
        raise SCPIError("Invalid SCPI binary block length field")
    length = read_exact(int(digits))
    if not length.isdigit():
        raise SCPIError("Invalid SCPI binary payload size")
    payload_size = int(length)
    if not 0 < payload_size <= max_bytes:
        raise SCPIError(
            f"Invalid SCPI binary payload size: header declares {payload_size} bytes, "
            f"allowed range is 1 to {max_bytes}"
        )
    return read_exact(payload_size)


def _make_connection(host, port, timeout, socket_factory, usb_resource):
    if (host is None) == (usb_resource is None):
        raise ValueError("Specify exactly one of host or usb_resource")
    if usb_resource is not None:
        from .usbtmc import _USBTMCConnection

        return _USBTMCConnection(usb_resource, timeout)
    return _SCPIConnection(host, port, timeout, socket_factory)
