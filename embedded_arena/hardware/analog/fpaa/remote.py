"""Hold an exclusive PiKa programming session over an OpenSSH connection."""

import argparse
import base64
import binascii
import json
import math
import os
import select
import shlex
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from .ahf import _decode_ahf
from .exceptions import AHFError, FPAAError, PiKaConnectionError
from .pika import PiKaDriver, PiKaStatus
from .transport import MAX_TRANSFER_BYTES

_LOCK_PATH = Path("/run/lock/analogarena-pika.lock")
_MAX_FILE_BYTES = MAX_TRANSFER_BYTES * 4  # Two hex digits and CRLF per byte.
_MAX_MESSAGE_BYTES = ((_MAX_FILE_BYTES + 2) // 3) * 4 + 1024


class RemotePiKaError(PiKaConnectionError):
    """The SSH session or the remote PiKa operation failed."""

    def __init__(self, message: str, *, code: str = "connection") -> None:
        super().__init__(message)
        self.code = code


class RemotePiKaTimeout(RemotePiKaError):
    """The SSH startup or an operation exceeded its deadline."""


def _encode(message: dict) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n"


def _reply(output, **message) -> None:
    output.write(_encode(message))
    output.flush()


def _serve(source, output, lock_path: Path) -> None:
    import fcntl

    try:
        with lock_path.open("a") as board_lock:
            try:
                fcntl.flock(board_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                _reply(output, ok=False, code="busy", error="The PiKa is already in use")
                return

            with PiKaDriver(chip_select_mode="remapped") as driver:
                _reply(output, ok=True)
                while line := source.readline(_MAX_MESSAGE_BYTES + 1):
                    if len(line) > _MAX_MESSAGE_BYTES or not line.endswith(b"\n"):
                        _reply(output, ok=False, code="protocol", error="Invalid request size")
                        return
                    try:
                        request = json.loads(line)
                        operation = request.get("operation") if isinstance(request, dict) else None
                        if operation == "close":
                            break
                        if operation == "status":
                            status = driver.get_status()
                        elif operation == "load":
                            status = _load_remote(driver, request.get("ahf"))
                        else:
                            raise ValueError("Unknown PiKa operation")
                    except AHFError as exc:
                        _reply(output, ok=False, code="configuration", error=str(exc))
                    except FPAAError as exc:
                        _reply(output, ok=False, code="hardware", error=str(exc))
                    except (ValueError, UnicodeError) as exc:
                        _reply(output, ok=False, code="protocol", error=str(exc))
                    else:
                        _reply(output, ok=True, status=asdict(status))
                else:
                    return  # Disconnect or local EOF. The context releases GPIO and SPI.
        _reply(output, ok=True)  # Acknowledge close only after hardware and lock are released.
    except BrokenPipeError:
        return
    except (FPAAError, OSError) as exc:
        with suppress(BrokenPipeError):
            _reply(output, ok=False, code="hardware", error=str(exc))


def _load_remote(driver: PiKaDriver, encoded: str | None) -> PiKaStatus:
    if not isinstance(encoded, str):
        raise AHFError("Expected a base64-encoded AHF file")
    try:
        contents = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AHFError("Invalid base64 AHF file") from exc
    if len(contents) > _MAX_FILE_BYTES:
        raise AHFError("AHF file exceeds the remote transfer size limit")
    with TemporaryDirectory(prefix="pika-") as directory:
        path = Path(directory) / "configuration.ahf"
        path.write_bytes(contents)
        return driver.load_configuration(path)


class RemotePiKaController:
    """Program and monitor a PiKa over SSH while the Pi owns its SPI and GPIO."""

    def __init__(
        self, host: str, *, remote_python: str = "python3", timeout: float = 10.0,
    ) -> None:
        """Use an OpenSSH host or user@host and a per-operation timeout in seconds."""
        if not host or not remote_python:
            raise ValueError("host and remote_python must be nonempty")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        self._command = [
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "--", host, f"{shlex.quote(remote_python)} -m {__name__} --serve",
        ]
        self._timeout = timeout
        self._lock = Lock()
        self._process = None
        self._pending = bytearray()

    def connect(self) -> None:
        """Start the SSH worker and acquire the Pi's exclusive board lock."""
        with self._lock:
            if self._process is not None:
                return
            try:
                self._process = subprocess.Popen(
                    self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                )
                self._exchange(None)
            except BaseException as exc:
                self._stop()
                if isinstance(exc, OSError):
                    raise RemotePiKaError(f"Could not start SSH: {exc}") from exc
                raise

    def load_configuration(self, path: str | Path) -> PiKaStatus:
        """Validate and transfer the explicitly selected AHF file, then return GPIO status."""
        try:
            with Path(path).open("rb") as source:
                contents = source.read(_MAX_FILE_BYTES + 1)
        except OSError as exc:
            raise AHFError(f"Could not read AHF file {path}: {exc}") from exc
        if (
            len(contents) > _MAX_FILE_BYTES
            or len(_decode_ahf(contents, path)) > MAX_TRANSFER_BYTES
        ):
            raise AHFError(f"{path}: exceeds the remote AHF transfer limit")
        return self._status_request(
            "load", ahf=base64.b64encode(contents).decode("ascii"),
        )

    def get_status(self) -> PiKaStatus:
        """Read the current raw GPIO levels without resetting the board."""
        return self._status_request("status")

    def _status_request(self, operation: str, **fields) -> PiKaStatus:
        with self._lock:
            response = self._exchange({"operation": operation, **fields})
            status = response.get("status")
            keys = ("cfgflg_b", "activate", "err_b")
            if not isinstance(status, dict) or any(
                type(status.get(key)) is not bool for key in keys
            ):
                self._stop()
                raise RemotePiKaError("Invalid PiKa status response", code="protocol")
            return PiKaStatus(**{key: status[key] for key in keys})

    def _exchange(self, request: dict | None) -> dict:
        if self._process is None:
            raise RemotePiKaError("Call connect() before accessing the remote PiKa")
        deadline = time.monotonic() + self._timeout
        operation = request["operation"] if request is not None else "startup"

        def remaining() -> float:
            return max(0.0, deadline - time.monotonic())

        try:
            if request is not None:
                pipe = self._process.stdin
                data = memoryview(_encode(request))
                while data:
                    if not select.select([], [pipe], [], remaining())[1]:
                        raise TimeoutError
                    # At most PIPE_BUF bytes after select on a Linux pipe.
                    data = data[os.write(pipe.fileno(), data[:4096]):]

            pipe = self._process.stdout
            while b"\n" not in self._pending:
                if len(self._pending) >= _MAX_MESSAGE_BYTES:
                    raise ValueError("SSH response exceeded the protocol limit")
                if not select.select([pipe], [], [], remaining())[0]:
                    raise TimeoutError
                chunk = os.read(pipe.fileno(), _MAX_MESSAGE_BYTES - len(self._pending))
                if not chunk:
                    raise EOFError("SSH ended before replying")
                self._pending.extend(chunk)
            line, _, rest = self._pending.partition(b"\n")
            self._pending = rest
            response = json.loads(line)
            if not isinstance(response, dict) or type(response.get("ok")) is not bool:
                raise ValueError("Invalid SSH response")
        except TimeoutError as exc:
            self._stop(force=True)
            raise RemotePiKaTimeout(f"Remote PiKa {operation} timed out", code="timeout") from exc
        except (OSError, EOFError, ValueError) as exc:
            self._stop(force=True)
            raise RemotePiKaError(f"Remote PiKa {operation} failed: {exc}") from exc
        if not response["ok"]:
            raise RemotePiKaError(
                str(response.get("error", "Remote operation failed")),
                code=str(response.get("code", "hardware")),
            )
        return response

    def _stop(self, *, force: bool = False) -> None:
        process, self._process = self._process, None
        self._pending.clear()
        if process is not None:
            with suppress(OSError):
                process.stdin.close()
            with suppress(OSError):
                process.stdout.close()
            if force:
                with suppress(OSError):
                    process.kill()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                with suppress(OSError):
                    process.kill()
                process.wait()

    def close(self) -> None:
        """Release the board on the Pi and close SSH. Repeated calls are safe."""
        with self._lock:
            if self._process is not None:
                try:
                    with suppress(RemotePiKaError):
                        self._exchange({"operation": "close"})
                finally:
                    self._stop()

    def __enter__(self) -> "RemotePiKaController":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if exc_type is None:
            self.close()
        else:
            with suppress(RemotePiKaError):
                self.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true", required=True)
    parser.parse_args()
    _serve(sys.stdin.buffer, sys.stdout.buffer, _LOCK_PATH)


if __name__ == "__main__":
    main()
