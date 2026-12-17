# File: remote.py
# Purpose: Hold one Raspberry Pi board lease across host requests over SSH.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# 12/8/26
# Author: Aaron Wong
"""Hold an exclusive PiKa programming session over an OpenSSH connection.

Implements both ends of a newline-delimited JSON-over-stdio bridge so a host
workstation can program and monitor the PiKa FPAA HAT attached to a Raspberry Pi:
  - Client side (`RemotePiKaController`): Launches `ssh -T ... -m <module> --serve`
    in batch mode and sends bounded, deadline-enforced JSON requests (`load`,
    `status`, `close`).
  - Server side (`--serve` / `_serve`): Runs on the Raspberry Pi, acquires a
    non-blocking advisory file lock (`fcntl.flock`) on `/run/lock/analogarena-pika.lock`
    to prevent concurrent board access, opens `PiKaDriver`, and executes SPI/GPIO
    transfers locally.
"""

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

# System-wide advisory lock path on the Raspberry Pi to serialize PiKa HAT ownership.
_LOCK_PATH = Path("/run/lock/analogarena-pika.lock")

# Upper bound on raw ASCII AHF file size before base64 expansion (~4 ASCII bytes per binary byte).
_MAX_FILE_BYTES = MAX_TRANSFER_BYTES * 4  # Two hex digits and CRLF per byte.

# Maximum single newline-delimited JSON frame accepted over the SSH stdio channel.
_MAX_MESSAGE_BYTES = 32_768


class RemotePiKaError(PiKaConnectionError):
    """The SSH session or the remote PiKa operation failed.

    Carries a machine-readable `code` (`connection`, `busy`, `configuration`,
    `hardware`, `protocol`, or `timeout`) alongside the human-readable message.
    """

    def __init__(self, message: str, *, code: str = "connection") -> None:
        """Attach a protocol error code to the human-readable connection or worker message."""
        super().__init__(message)
        self.code = code


class RemotePiKaTimeout(RemotePiKaError):
    """The SSH startup or an operation exceeded its deadline."""


def _encode(message: dict) -> bytes:
    """Serialize a protocol dictionary as a compact, newline-terminated ASCII JSON frame."""
    return json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n"


def _reply(output, **message) -> None:
    """Write and immediately flush one JSON response frame to the server's stdout pipe."""
    output.write(_encode(message))
    output.flush()


def _serve(source, output, lock_path: Path) -> None:
    """Run the Raspberry Pi stdio server loop under an exclusive board lock.

    Acquires `lock_path` non-blockingly so a second session immediately receives
    `code="busy"`, initializes `PiKaDriver(chip_select_mode="remapped")`, signals
    readiness (`{"ok": true}`), and services `status`, `load`, and `close` frames
    until requested to exit or EOF is reached.
    """
    import fcntl

    try:
        with lock_path.open("a") as board_lock:
            # Fail fast if another process currently owns the PiKa HAT.
            try:
                fcntl.flock(board_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                _reply(output, ok=False, code="busy", error="The PiKa is already in use")
                return

            # Claim GPIO and SPI0 on the Pi; exiting this `with` block releases hardware cleanly.
            with PiKaDriver(chip_select_mode="remapped") as driver:
                # Signal to the SSH client that the board lock and GPIO/SPI are ready.
                _reply(output, ok=True)

                # Read bounded request lines until EOF or an explicit `close` operation.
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
    """Decode a base64 AHF payload into an ephemeral temp file and flash the PiKa HAT."""
    if not isinstance(encoded, str):
        raise AHFError("Expected a base64-encoded AHF file")
    try:
        contents = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AHFError("Invalid base64 AHF file") from exc
    if len(contents) > _MAX_FILE_BYTES:
        raise AHFError("AHF file exceeds the remote transfer size limit")

    # Stage the decoded ASCII AHF file briefly on the Pi so PiKaDriver can validate and load it.
    with TemporaryDirectory(prefix="pika-") as directory:
        path = Path(directory) / "configuration.ahf"
        path.write_bytes(contents)
        return driver.load_configuration(path)


class RemotePiKaController:
    """Program and monitor a PiKa over SSH while the Pi owns its SPI and GPIO.

    Each controller owns an SSH child and serializes requests over its
    pipes. Entering the context acquires the worker's board lock. Closing
    requests remote cleanup before reaping the local child."""

    def __init__(
        self, host: str, *, remote_python: str = "python3", timeout: float = 10.0,
    ) -> None:
        """Use an OpenSSH host or user@host and a per-operation timeout in seconds."""
        if not host or not remote_python:
            raise ValueError("host and remote_python must be nonempty")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")

        # Run SSH in non-interactive BatchMode with strict host-key verification.
        self._command = [
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "--", host, f"{shlex.quote(remote_python)} -m {__name__} --serve",
        ]
        self._timeout = timeout
        self._lock = Lock()  # Allow only one request in flight on the stdio channel.
        self._process = None  # Local SSH child holding the remote lease.
        self._pending = bytearray()  # Unread bytes retained across pipe reads.

    def connect(self) -> None:
        """Start the SSH worker and acquire the Pi's exclusive board lock."""
        with self._lock:
            if self._process is not None:
                return
            try:
                # Spawn unbuffered stdin/stdout pipes so os.read/os.write interact cleanly with select().
                self._process = subprocess.Popen(
                    self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                    # Let the controller send "close" before SSH exits on terminal Ctrl+C.
                    start_new_session=True,
                )
                # Wait for the remote server's initial {"ok": true} handshake frame.
                self._exchange(None)
            except BaseException as exc:
                self._stop()
                if isinstance(exc, OSError):
                    raise RemotePiKaError(f"Could not start SSH: {exc}") from exc
                raise

    def load_configuration(self, path: str | Path) -> PiKaStatus:
        """Validate and transfer the explicitly selected AHF file, then return GPIO status."""
        # Read and pre-validate the AHF file locally before sending anything over SSH.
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
        """Send an operation expecting a `status` dict and unpack it into `PiKaStatus`."""
        with self._lock:
            response = self._exchange({"operation": operation, **fields})
            status = response.get("status")
            keys = ("cfgflg_b", "activate", "err_b")
            # Enforce exact boolean types on all three status pins before constructing PiKaStatus.
            if not isinstance(status, dict) or any(
                type(status.get(key)) is not bool for key in keys
            ):
                self._stop()
                raise RemotePiKaError("Invalid PiKa status response", code="protocol")
            return PiKaStatus(**{key: status[key] for key in keys})

    def _exchange(self, request: dict | None) -> dict:
        """Write an optional request frame and read one JSON response before `self._timeout`.

        Uses `select.select` with a monotonic deadline on raw file descriptors so
        large AHF payloads never deadlock on full pipe buffers and hung SSH links
        raise `RemotePiKaTimeout`.
        """
        if self._process is None:
            raise RemotePiKaError("Call connect() before accessing the remote PiKa")
        # Share one timeout across partial writes, reads and response framing.
        deadline = time.monotonic() + self._timeout
        operation = request["operation"] if request is not None else "startup"

        def remaining() -> float:
            """Return seconds left in the shared request and response deadline, clamped at
            zero.
            """
            return max(0.0, deadline - time.monotonic())

        try:
            # 1. Stream the serialized JSON request frame to SSH stdin in <=4096-byte chunks.
            if request is not None:
                pipe = self._process.stdin
                data = memoryview(_encode(request))
                while data:
                    if not select.select([], [pipe], [], remaining())[1]:
                        raise TimeoutError
                    # At most PIPE_BUF bytes after select on a Linux pipe.
                    data = data[os.write(pipe.fileno(), data[:4096]):]

            # 2. Read from SSH stdout until a complete newline-delimited JSON frame arrives.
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

            # 3. Split off the single response line (preserving any trailing bytes) and validate JSON.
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
        """Close local SSH pipes and reap the child process (killing it if forced or hung)."""
        process, self._process = self._process, None
        self._pending.clear()
        if process is not None:
            process.stdin.close()
            process.stdout.close()
            if force:
                process.kill()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def close(self) -> None:
        """Release the board on the Pi and close SSH. Repeated calls are safe."""
        with self._lock:
            if self._process is not None:
                try:
                    self._exchange({"operation": "close"})
                finally:
                    self._stop()

    def __enter__(self) -> "RemotePiKaController":
        """Connect over SSH, acquire the remote PiKa lock, and return this controller."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        """Close the remote session, suppressing close errors if an exception is active."""
        if exc_type is None:
            self.close()
        else:
            with suppress(RemotePiKaError):
                self.close()


def main() -> None:
    """CLI entrypoint invoked over SSH (`python3 -m ...remote --serve`) on the Raspberry Pi."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true", required=True)
    parser.parse_args()
    _serve(sys.stdin.buffer, sys.stdout.buffer, _LOCK_PATH)


if __name__ == "__main__":
    main()