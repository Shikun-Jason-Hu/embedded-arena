# File: _scpi.py
# Purpose: Frame SCPI commands and parse bounded binary replies over TCP or USB.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""SCPI over TCP and shared definite-length binary block framing."""

import socket
from collections.abc import Callable
from contextlib import suppress


class SCPIError(RuntimeError):
    """A SCPI connection, transfer, or response failed."""


class _SCPIConnection:
    """Own a TCP socket and its buffered response reader for one SCPI instrument. A failed
    exchange discards both handles to prevent reuse of a partial frame.
    """
    preferred_block_bytes: int | None = None  # TCP adds no transport-specific chunk limit.

    def __init__(
        self, host: str, port: int, timeout: float,
        socket_factory: Callable[..., socket.socket],
    ) -> None:
        """Store host, port, timeout in seconds and the socket factory for lazy connection."""
        self._address = (host, port)
        self._timeout = timeout
        self._socket_factory = socket_factory
        self._socket = None
        self._reader = None  # Buffered binary stream paired with the socket.

    def connect(self) -> None:
        """Open the socket and reader once. Raise SCPIError after unwinding a failed setup."""
        if self._socket is not None:
            return
        try:
            self._socket = self._socket_factory(self._address, self._timeout)
            self._reader = self._socket.makefile("rb")
        except OSError as exc:
            self._discard()
            raise SCPIError(f"Could not connect to {self._address}: {exc}") from exc

    def close(self) -> None:
        """Release reader and socket even if the first close fails. Report I/O errors as
        SCPIError.
        """
        # Detach both handles first so a second close cannot reuse a broken stream.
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
        """Suppress secondary close errors to preserve the original transfer failure."""
        with suppress(SCPIError):
            self.close()

    def write(self, command: str) -> None:
        """Send one ASCII command with LF framing. Drop the connection on a socket error."""
        if self._socket is None:
            raise SCPIError("Call connect() before sending SCPI commands")
        try:
            self._socket.sendall(command.encode("ascii") + b"\n")
        except OSError as exc:
            self._discard()
            raise SCPIError(f"Could not send {command}: {exc}") from exc

    def _read_exact(self, size: int) -> bytes:
        """Return exactly size bytes or raise SCPIError on premature EOF."""
        data = self._reader.read(size)
        if len(data) != size:
            raise SCPIError("Unexpected end of SCPI response")
        return data

    def _response_start(self) -> bytes:
        """Return the first byte after any CR/LF left by the preceding response."""
        first = self._read_exact(1)
        # Binary replies can have two LF terminators. Skip them only outside the payload.
        while first in (b"\n", b"\r"):
            first = self._read_exact(1)
        return first

    def query(self, command: str) -> str:
        """Send command and return stripped ASCII text. Discard the stream on invalid framing
        or decoding.
        """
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
        """Send command and return up to max_bytes of binary payload. Framing errors
        invalidate the connection.
        """
        self.write(command)
        try:
            return _read_block(self._read_exact, self._response_start(), max_bytes)
        except (OSError, SCPIError) as exc:
            self._discard()
            raise SCPIError(f"Could not read response to {command}: {exc}") from exc


def _read_block(read_exact: Callable[[int], bytes], first: bytes, max_bytes: int) -> bytes:
    """Parse a definite-length block starting at first. Use read_exact for each field and
    reject invalid lengths with SCPIError before requesting more than max_bytes of
    payload.
    """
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
    # The first digit counts decimal length bytes, not waveform samples.
    digits = read_exact(1)
    if not b"1" <= digits <= b"9":
        raise SCPIError("Invalid SCPI binary block length field")
    length = read_exact(int(digits))
    if not length.isdigit():
        raise SCPIError("Invalid SCPI binary payload size")
    # Bound the declared length before requesting the binary body.
    payload_size = int(length)
    if not 0 < payload_size <= max_bytes:
        raise SCPIError(
            f"Invalid SCPI binary payload size: header declares {payload_size} bytes, "
            f"allowed range is 1 to {max_bytes}"
        )
    return read_exact(payload_size)


def _make_connection(host, port, timeout, socket_factory, usb_resource):
    """Return an unopened connection with a timeout in seconds. Require exactly one TCP host
    or USB resource. Only TCP uses port and socket_factory.
    """
    if (host is None) == (usb_resource is None):
        raise ValueError("Specify exactly one of host or usb_resource")
    # Defer the optional VISA import for TCP-only installations.
    if usb_resource is not None:
        from .usbtmc import _USBTMCConnection

        return _USBTMCConnection(usb_resource, timeout)
    return _SCPIConnection(host, port, timeout, socket_factory)
