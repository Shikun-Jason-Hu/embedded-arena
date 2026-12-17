"""SCPI over TCP and shared definite-length binary block framing."""

import socket
from collections.abc import Callable
from contextlib import suppress


class SCPIError(RuntimeError):
    """A SCPI connection, transfer, or response failed."""


class _SCPIConnection:
    """Own a TCP socket and buffered reader for one instrument.

    The reader shares the socket lifetime. A failed transfer discards the stream so a
    partial reply cannot contaminate the next query.
    """
    preferred_block_bytes: int | None = None  # TCP imposes no additional chunk budget.

    def __init__(
        self, host: str, port: int, timeout: float,
        socket_factory: Callable[..., socket.socket],
    ) -> None:
        """Store the endpoint and socket factory without opening the connection.

        Args:
            host: Instrument hostname or IP address.
            port: TCP port for SCPI commands.
            timeout: I/O timeout in seconds.
            socket_factory: Callable opening a TCP socket from an address and timeout.
        """
        self._address = (host, port)
        self._timeout = timeout
        self._socket_factory = socket_factory
        self._socket = None
        self._reader = None  # Binary stream paired with the current socket.

    def connect(self) -> None:
        """Open the socket and buffered reader once.

        Connection failures raise SCPIError.
        """
        if self._socket is not None:
            return
        try:
            # Keep a buffered reader for replies that span multiple TCP packets.
            self._socket = self._socket_factory(self._address, self._timeout)
            self._reader = self._socket.makefile("rb")
        except OSError as exc:
            self._discard()
            raise SCPIError(f"Could not connect to {self._address}: {exc}") from exc

    def close(self) -> None:
        """Release both handles even when closing the reader fails.

        Unsuccessful cleanup raises SCPIError.
        """
        # Detach both handles first so cleanup can be retried safely.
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
        """Suppress cleanup errors so the original transfer failure reaches the caller."""
        with suppress(SCPIError):
            self.close()

    def write(self, command: str) -> None:
        """Send command with LF termination. Raise SCPIError on a closed or failed session."""
        if self._socket is None:
            raise SCPIError("Call connect() before sending SCPI commands")
        try:
            # Terminate the ASCII command once, even if TCP splits the write.
            self._socket.sendall(command.encode("ascii") + b"\n")
        except OSError as exc:
            self._discard()
            raise SCPIError(f"Could not send {command}: {exc}") from exc

    def _read_exact(self, size: int) -> bytes:
        """Return exactly size bytes from the buffered socket or raise SCPIError on EOF."""
        data = self._reader.read(size)
        if len(data) != size:
            raise SCPIError("Unexpected end of SCPI response")
        return data

    def _response_start(self) -> bytes:
        """Return the first byte after CR/LF terminators or raise SCPIError on EOF."""
        first = self._read_exact(1)
        # Binary replies can have two LF terminators. Skip them only outside the payload.
        while first in (b"\n", b"\r"):
            first = self._read_exact(1)
        return first

    def query(self, command: str) -> str:
        """Return the stripped ASCII reply to command or raise SCPIError on transfer failure."""
        self.write(command)
        try:
            first = self._response_start()
            # Limit text replies and reject an incomplete line before decoding.
            tail = self._reader.readline(4096)
            if not tail.endswith(b"\n"):
                raise SCPIError("Unterminated SCPI text response")
            return (first + tail).decode("ascii").strip()
        except (OSError, UnicodeError, SCPIError) as exc:
            self._discard()
            raise SCPIError(f"Could not read response to {command}: {exc}") from exc

    def query_block(self, command: str, max_bytes: int) -> bytes:
        """Read one definite-length binary response and discard the session on failure.

        Return the payload bytes. Invalid framing, excessive length or transfer failure
        raises SCPIError.

        Args:
            command: SCPI command without a trailing line terminator.
            max_bytes: Upper bound on payload bytes, excluding framing.
        """
        self.write(command)
        try:
            # Leave binary data untouched, including embedded line breaks.
            return _read_block(self._read_exact, self._response_start(), max_bytes)
        except (OSError, SCPIError) as exc:
            self._discard()
            raise SCPIError(f"Could not read response to {command}: {exc}") from exc


def _read_block(read_exact: Callable[[int], bytes], first: bytes, max_bytes: int) -> bytes:
    """Read a definite-length SCPI payload, rejecting sizes above max_bytes.

    Return the payload bytes. Malformed headers and invalid lengths raise SCPIError.

    Args:
        read_exact: Transport callback returning the requested number of bytes.
        first: First response byte already consumed from the transport.
        max_bytes: Upper bound on payload bytes, excluding framing.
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
    # In #<n><length>, n counts the decimal digits used to encode the byte length.
    digits = read_exact(1)
    if not b"1" <= digits <= b"9":
        raise SCPIError("Invalid SCPI binary block length field")
    length = read_exact(int(digits))
    if not length.isdigit():
        raise SCPIError("Invalid SCPI binary payload size")
    # Validate the advertised size before requesting any payload bytes.
    payload_size = int(length)
    if not 0 < payload_size <= max_bytes:
        raise SCPIError(
            f"Invalid SCPI binary payload size: header declares {payload_size} bytes, "
            f"allowed range is 1 to {max_bytes}"
        )
    return read_exact(payload_size)


def _make_connection(host, port, timeout, socket_factory, usb_resource):
    """Select one transport without contacting the instrument.

    Return an unopened TCP or USB connection. Missing or conflicting targets raise
    ValueError.

    Args:
        host: TCP hostname or IP address, omitted for USB.
        port: TCP port for SCPI commands.
        timeout: I/O timeout in seconds.
        socket_factory: Callable opening a TCP socket from an address and timeout.
        usb_resource: USB VISA INSTR name, omitted for TCP.
    """
    if (host is None) == (usb_resource is None):
        raise ValueError("Specify exactly one of host or usb_resource")
    # Keep TCP-only installations independent of the optional VISA backend.
    if usb_resource is not None:
        from .usbtmc import _USBTMCConnection

        return _USBTMCConnection(usb_resource, timeout)
    return _SCPIConnection(host, port, timeout, socket_factory)
