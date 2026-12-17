# File: usbtmc.py
# Purpose: Share VISA resources and reassemble USBTMC instrument responses.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""USBTMC discovery and SCPI transport via the optional PyVISA-py backend."""

import math
import re
from contextlib import contextmanager, suppress
from threading import Lock

from ._scpi import SCPIError, _read_block

_USB_RESOURCE = re.compile(r"USB\d*::.+::INSTR", re.IGNORECASE)
_BLOCK_OVERHEAD = 144  # Optional ASCII prefix, definite-length header and CR/LF.
_manager_lock = Lock()
_manager = None
_manager_users = 0  # Active sessions and discovery operations sharing the backend.


def _new_manager():
    """Return a PyVISA Python backend manager or raise SCPIError if PyVISA is missing."""
    try:
        import pyvisa
    except ImportError as exc:
        raise SCPIError("USBTMC requires the EmbeddedArena usbtmc extra and libusb") from exc
    return pyvisa.ResourceManager("@py")


@contextmanager
def _visa_manager():
    # PyVISA shares the ResourceManager for a backend. Closing it also closes
    # its open resources, so keep it alive while any driver or discovery uses it.
    """Yield the shared VISA manager and close it when the last lease exits."""
    global _manager, _manager_users
    with _manager_lock:
        if _manager is None:
            _manager = _new_manager()
        manager = _manager
        _manager_users += 1
    try:
        yield manager
    finally:
        with _manager_lock:
            _manager_users -= 1
            if _manager_users == 0:
                _manager = None
                manager.close()


def discover_usbtmc() -> tuple[str, ...]:
    """List USBTMC VISA resource names without sending instrument commands."""
    try:
        with _visa_manager() as manager:
            return tuple(
                name for name in manager.list_resources("USB?*::INSTR")
                if _USB_RESOURCE.fullmatch(name)
            )
    except Exception as exc:
        raise SCPIError(f"Could not discover USBTMC instruments: {exc}") from exc


class _USBTMCConnection:
    """Own one USB instrument and its manager lease. The byte budget guides waveform chunking
    while the SCPI header determines the actual payload size.
    """
    preferred_block_bytes = 256 * 1024  # Preferred payload per waveform request, in bytes.

    def __init__(self, resource: str, timeout: float) -> None:
        """Validate the VISA resource name and round the timeout in seconds up to whole
        milliseconds.
        """
        if not _USB_RESOURCE.fullmatch(resource):
            raise ValueError("usb_resource must be a USB VISA INSTR resource name")
        self._name = resource
        self._timeout_ms = math.ceil(timeout * 1000)
        self._lease = None  # Keeps the shared manager alive while the instrument is open.
        self._instrument = None

    def connect(self) -> None:
        """Acquire a manager lease and open the instrument for binary reads. Unwind partial
        setup on failure.
        """
        if self._instrument is not None:
            return
        try:
            lease = _visa_manager()
            manager = lease.__enter__()
            self._lease = lease
            self._instrument = manager.open_resource(self._name)
            self._instrument.timeout = self._timeout_ms
            # Waveform data may contain LF bytes inside the binary payload.
            self._instrument.read_termination = None
            self._instrument.write_termination = "\n"
            self._instrument.send_end = True
        except BaseException as exc:
            self._discard()
            if isinstance(exc, Exception):
                raise SCPIError(f"Could not open USBTMC resource {self._name}: {exc}") from exc
            raise

    def close(self) -> None:
        """Close the instrument before releasing its manager lease. Report cleanup failures
        as SCPIError.
        """
        # Detach handles before cleanup so repeated close calls cannot release a lease twice.
        instrument, self._instrument = self._instrument, None
        lease, self._lease = self._lease, None
        try:
            try:
                if instrument is not None:
                    instrument.close()
            finally:
                if lease is not None:
                    lease.__exit__(None, None, None)
        except Exception as exc:
            raise SCPIError(f"Could not close USBTMC resource {self._name}: {exc}") from exc

    def _discard(self) -> None:
        """Suppress secondary close errors to preserve the original transfer failure."""
        with suppress(SCPIError):
            self.close()

    def write(self, command: str) -> None:
        """Send command through the open VISA session. Discard the handle on transfer
        failure.
        """
        if self._instrument is None:
            raise SCPIError("Call connect() before sending SCPI commands")
        try:
            self._instrument.write(command)
        except Exception as exc:
            self._discard()
            raise SCPIError(f"Could not send {command} over USBTMC: {exc}") from exc

    def query(self, command: str) -> str:
        """Return the text reply to command or raise SCPIError if the USB exchange fails."""
        self.write(command)
        try:
            response = self._instrument.read_raw().decode("ascii").strip()
            if not response or "\n" in response or "\r" in response:
                raise SCPIError("Expected one USBTMC SCPI text response")
            return response
        except Exception as exc:
            self._discard()
            raise SCPIError(f"Could not read USBTMC response to {command}: {exc}") from exc

    def query_block(self, command: str, max_bytes: int) -> bytes:
        """Return a binary reply bounded by max_bytes. Discard the session on framing or
        transfer errors.
        """
        self.write(command)
        try:
            # Size the first request for the entire planned block. Some pyvisa-py
            # versions return VISA success at the transfer size without USBTMC EOM.
            response = bytearray(self._instrument.read_raw(size=max_bytes + _BLOCK_OVERHEAD))
            position = 0  # First unconsumed byte in the accumulated USB reply.

            def read_exact(size: int) -> bytes:
                """Consume size bytes, reading USB continuations or raising SCPIError on EOF."""
                nonlocal position
                end = position + size
                # A full USB transfer can end in the middle of a SCPI field.
                while len(response) < end:
                    remaining = end - len(response)
                    try:
                        chunk = self._instrument.read_raw(size=remaining + _BLOCK_OVERHEAD)
                        if not chunk:
                            raise SCPIError("No data returned on continuation read")
                    except Exception as exc:
                        available = len(response) - position
                        raise SCPIError(
                            f"Incomplete USBTMC binary response: expected {size} bytes "
                            f"for the current block field, received {available} "
                            f"({len(response)} total response bytes): {exc}"
                        ) from exc
                    response.extend(chunk)
                data = bytes(response[position:end])
                position = end
                return data

            first = read_exact(1)
            while first in (b"\r", b"\n"):
                first = read_exact(1)
            payload = _read_block(read_exact, first, max_bytes)
            if response[position:].strip(b"\r\n"):
                raise SCPIError("Unexpected data after USBTMC binary payload")
            return payload
        except Exception as exc:
            self._discard()
            raise SCPIError(f"Could not read USBTMC response to {command}: {exc}") from exc
