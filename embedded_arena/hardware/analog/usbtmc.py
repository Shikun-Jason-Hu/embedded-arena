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
_manager_users = 0


def _new_manager():
    try:
        import pyvisa
    except ImportError as exc:
        raise SCPIError("USBTMC requires the EmbeddedArena usbtmc extra and libusb") from exc
    return pyvisa.ResourceManager("@py")


@contextmanager
def _visa_manager():
    # PyVISA shares the ResourceManager for a backend. Closing it also closes
    # its open resources, so keep it alive while any driver or discovery uses it.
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
    preferred_block_bytes = 256 * 1024

    def __init__(self, resource: str, timeout: float) -> None:
        if not _USB_RESOURCE.fullmatch(resource):
            raise ValueError("usb_resource must be a USB VISA INSTR resource name")
        self._name = resource
        self._timeout_ms = math.ceil(timeout * 1000)
        self._lease = None
        self._instrument = None

    def connect(self) -> None:
        if self._instrument is not None:
            return
        try:
            lease = _visa_manager()
            manager = lease.__enter__()
            self._lease = lease
            self._instrument = manager.open_resource(self._name)
            self._instrument.timeout = self._timeout_ms
            self._instrument.read_termination = None
            self._instrument.write_termination = "\n"
            self._instrument.send_end = True
        except BaseException as exc:
            self._discard()
            if isinstance(exc, Exception):
                raise SCPIError(f"Could not open USBTMC resource {self._name}: {exc}") from exc
            raise

    def close(self) -> None:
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
        with suppress(SCPIError):
            self.close()

    def write(self, command: str) -> None:
        if self._instrument is None:
            raise SCPIError("Call connect() before sending SCPI commands")
        try:
            self._instrument.write(command)
        except Exception as exc:
            self._discard()
            raise SCPIError(f"Could not send {command} over USBTMC: {exc}") from exc

    def query(self, command: str) -> str:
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
        self.write(command)
        try:
            # Size the first request for the entire planned block. Some pyvisa-py
            # versions return VISA success at the transfer size without USBTMC EOM.
            response = bytearray(self._instrument.read_raw(size=max_bytes + _BLOCK_OVERHEAD))
            position = 0

            def read_exact(size: int) -> bytes:
                """Consume one SCPI field across USB reads, retaining bytes for the next field."""
                nonlocal position
                end = position + size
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
