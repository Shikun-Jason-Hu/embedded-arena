# File: compiler_reference.py
# Purpose: Preserve the earlier host compiler for comparison with the native path.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Host-side compiler boundary for the fixed AN231E04 demo."""

import fcntl
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .fpaa.ahf import read_ahf
from .fpaa.exceptions import AHFError
from .fpaa.transport import MAX_TRANSFER_BYTES

_MAX_EXPORT_BYTES = 16 * 1024  # Upper bound on the encoded file before AHF decoding.


@dataclass(frozen=True)
class CompiledAHF:
    """Pair the published AHF path with the worker receipt that identifies its originating
    request.
    """
    path: Path
    receipt: dict[str, Any]


@dataclass
class CompileFailure(Exception):
    """Carry a diagnostic code and message, optional receipt and candidate rejection flag
    across the compiler boundary.
    """
    code: str
    message: str
    candidate_error: bool = False
    receipt: dict[str, Any] | None = None

    def __str__(self) -> str:
        """Return the compiler message without the structured receipt."""
        return self.message


def _canonical(data: Any) -> bytes:
    """Return deterministic ASCII-compatible JSON bytes for hashing. Reject nonfinite values."""
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def make_request(circuit: dict[str, Any], *, profile_id: str) -> dict[str, Any]:
    """Snapshot a validated circuit and create a fresh request identity."""
    try:
        source = _canonical(circuit)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError("Circuit must be finite JSON data") from exc
    return {
        "schema_version": 1,
        "request_id": str(uuid4()),
        "profile_id": profile_id,
        "target": "AN231E04",
        "circuit_sha256": hashlib.sha256(source).hexdigest(),
        "circuit": json.loads(source),
    }


def windows_path(path: Path) -> str:
    """Translate an existing path on a Windows drive."""
    try:
        result = subprocess.run(
            ["wslpath", "-w", str(path.resolve(strict=True))],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        translated = result.stdout.rstrip("\r\n")
        if not re.fullmatch(r"[A-Za-z]:\\[^\r\n\x00]*", translated):
            raise ValueError("Expected an absolute Windows drive path")
        return translated
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        raise CompileFailure(
            "interop_path", "Cannot translate compiler path to a Windows drive"
        ) from exc


def _read_file(path: Path, limit: int) -> bytes:
    """Read up to limit bytes from a regular path. Raise ValueError for empty, oversized or
    nonregular input.
    """
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"{path.name} must be a regular file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError(f"{path.name} is empty or exceeds its size limit")
    return data


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Return a mapping from JSON field pairs, raising ValueError on repeated keys."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def verify_export(
    job_dir: Path, request: dict[str, Any], *, expected_build: str
) -> tuple[dict[str, Any], bytes]:
    """Validate the physical compiler receipt and return the original ASCII file bytes."""
    try:
        raw = _read_file(job_dir / "result.json", _MAX_EXPORT_BYTES)
        receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)
        # Reject unexpected receipt fields before trusting artifact metadata.
        fields = {
            "schema_version",
            "request_id",
            "circuit_sha256",
            "profile_id",
            "status",
            "backend",
            "build",
            "diagnostics",
        }
        if not isinstance(receipt, dict):
            raise TypeError("Expected a result object")
        status = receipt.get("status")
        if status == "ok":
            fields.add("artifact")
        if receipt.keys() != fields or status not in ("ok", "rejected", "error"):
            raise ValueError("Invalid result fields or status")
        if type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1:
            raise ValueError("Invalid result schema version")
        for key in ("request_id", "circuit_sha256", "profile_id"):
            if receipt[key] != request[key]:
                raise ValueError(f"Mismatched result {key}")
        if receipt["backend"] != "ad2-com" or receipt["build"] != expected_build:
            raise ValueError("Unexpected compiler backend or build")
        diagnostics = receipt["diagnostics"]
        if not isinstance(diagnostics, list) or len(diagnostics) > 8:
            raise ValueError("Invalid diagnostics list")
        for diagnostic in diagnostics:
            if (
                not isinstance(diagnostic, dict)
                or diagnostic.keys() not in ({"code", "message"}, {"code", "message", "path"})
                or not all(
                    isinstance(value, str) and value.isprintable() for value in diagnostic.values()
                )
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", diagnostic["code"])
                or len(diagnostic["message"]) > 512
                or ("path" in diagnostic and not diagnostic["path"].startswith("/"))
            ):
                raise ValueError("Invalid diagnostic")
        if status != "ok":
            detail = (
                diagnostics[0]
                if diagnostics
                else {
                    "code": "compile_failed",
                    "message": "Compiler returned a failure",
                }
            )
            raise CompileFailure(detail["code"], detail["message"], status == "rejected", receipt)
        # Verify the exported file against its declared identity before publication.
        artifact = receipt["artifact"]
        if (
            not isinstance(artifact, dict)
            or artifact.keys() != {"format", "filename", "byte_count", "sha256"}
            or artifact["format"] != "an231e04-primary-ahf"
            or artifact["filename"] != "design.ahf"
            or type(artifact["byte_count"]) is not int
        ):
            raise ValueError("Invalid artifact metadata")
        ahf_path = job_dir / "design.ahf"
        data = _read_file(ahf_path, _MAX_EXPORT_BYTES)
        if (
            len(data) != artifact["byte_count"]
            or hashlib.sha256(data).hexdigest() != artifact["sha256"]
        ):
            raise ValueError("AHF length or digest mismatch")
        if len(read_ahf(ahf_path)) > MAX_TRANSFER_BYTES:
            raise ValueError("AHF exceeds the PiKa transfer limit")
    except (OSError, ValueError, TypeError, KeyError, RecursionError, AHFError) as exc:
        raise CompileFailure("invalid_export", f"Invalid compiler export: {exc}") from exc
    return receipt, data


def compile_circuit(
    request: dict[str, Any],
    *,
    job_root: Path,
    script: Path,
    profile_path: Path,
    powershell: Path,
    expected_build: str,
    destination: Path,
    timeout_s: float = 60.0,
) -> CompiledAHF:
    """Launch one Windows compiler job and publish only a matched, valid AHF."""
    # Keep recovery state outside the disposable Windows job directory.
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    state = state / "embedded-arena/analog-demo"
    marker = state / "recovery-required.json"
    try:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("Compiler timeout must be finite and positive")
        if hashlib.sha256(_canonical(request["circuit"])).hexdigest() != request["circuit_sha256"]:
            raise CompileFailure("invalid_request", "Circuit changed after its request was created")
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Serialize launch and recovery checks across competing host processes.
        with (state / "compiler.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CompileFailure("compiler_busy", "A compiler job is already running") from exc
            if marker.exists():
                raise CompileFailure(
                    "recovery_required", "Resolve the outstanding Windows compiler job first"
                )

            # Stage immutable inputs under a fresh directory visible to Windows.
            request_bytes = _canonical(request)
            if len(request_bytes) > 65536:
                raise ValueError("Compiler request exceeds its size limit")
            job = Path(tempfile.mkdtemp(prefix="job.", dir=job_root.resolve(strict=True)))
            profile_copy = job / "profile.json"
            profile_copy.write_bytes(_read_file(profile_path.resolve(strict=True), 131072))
            (job / "request.json").write_bytes(request_bytes)
            # Translate the staged inputs before creating a persistent recovery marker.
            command = [
                str(powershell.resolve(strict=True)),
                "-NoProfile",
                "-NonInteractive",
                "-File",
                windows_path(script),
                windows_path(job),
                windows_path(profile_copy),
            ]
            with (
                (job / "stdout.log").open("wb") as stdout,
                (job / "stderr.log").open("wb") as stderr,
            ):
                marker.write_bytes(
                    _canonical({"job_dir": str(job), "request_id": request["request_id"]})
                )
                try:
                    result = subprocess.run(
                        command,
                        check=False,
                        shell=False,
                        cwd=job,
                        stdin=subprocess.DEVNULL,
                        stdout=stdout,
                        stderr=stderr,
                        timeout=timeout_s,
                    )
                except subprocess.TimeoutExpired as exc:
                    # On timeout, retain process details only for a matching worker identity.
                    process = job / "process.json"
                    try:
                        identity = json.loads(_read_file(process, 4096).decode("utf-8"))
                        if (
                            identity["request_id"] == request["request_id"]
                            and type(identity["pid"]) is int
                            and isinstance(identity["start_time_utc"], str)
                        ):
                            marker.write_bytes(
                                _canonical(
                                    {
                                        "job_dir": str(job),
                                        "request_id": request["request_id"],
                                        "pid": identity["pid"],
                                        "start_time_utc": identity["start_time_utc"],
                                    }
                                )
                            )
                    except (OSError, ValueError, KeyError, TypeError):
                        pass  # The original marker still identifies the job for manual recovery.
                    raise CompileFailure("compiler_timeout", "Windows compiler timed out") from exc
                except OSError as exc:
                    marker.unlink()
                    raise CompileFailure(
                        "compiler_launch", "Could not launch Windows PowerShell"
                    ) from exc
            if result.returncode:
                raise CompileFailure(
                    "compiler_exit", f"Windows compiler exited with code {result.returncode}"
                )
            try:
                # A successful process exit still requires a correlated receipt and valid AHF.
                receipt, data = verify_export(job, request, expected_build=expected_build)
            except CompileFailure as exc:
                if exc.receipt is not None:
                    marker.unlink()
                raise
            marker.unlink()
            # Publish from the destination filesystem so replacement stays atomic.
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as staged:
                temporary = Path(staged.name)
                try:
                    staged.write(data)
                    staged.close()
                    temporary.replace(destination)
                finally:
                    temporary.unlink(missing_ok=True)
            return CompiledAHF(destination, receipt)
    except (OSError, ValueError, KeyError) as exc:
        raise CompileFailure("compiler_io", f"Compiler job I/O failed: {exc}") from exc
