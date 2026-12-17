# File: compiler.py
# Purpose: Stage Windows AD2 jobs and publish verified AHF artifacts on the host.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# 12/9/26
# Author: Aaron Wong
"""WSL-to-Windows compiler boundary for the AN231E04 oscillator demo.

Manages the host-side compilation lifecycle across the WSL-to-Windows boundary:
  1. Canonicalizes circuit JSON payloads and computes deterministic SHA-256 hashes.
  2. Acquires an exclusive file lock (`fcntl.flock`) and writes a crash-recovery
     marker (`recovery-required.json`) before invoking Windows PowerShell.
  3. Runs `compile_an231e04.ps1` inside an isolated NTFS job directory to drive
     `AnadigmDesigner2.Application` COM automation and export `design.ahf`.
  4. Validates the returned `result.json` receipt, verifies `design.ahf` size,
     SHA-256 digest, and AHF bitstream framing, and atomically publishes the
     compiled `.ahf` artifact to the caller's requested destination.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as _dt
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .fpaa.ahf import read_ahf
from .fpaa.exceptions import AHFError
from .fpaa.transport import MAX_TRANSFER_BYTES

# Hard upper bounds and expected invariants enforced on compiler inputs/outputs.
MAX_RECEIPT_BYTES = 16 * 1024
MAX_AHF_FILE_BYTES = 16 * 1024
MAX_DIAGNOSTICS = 8
MAX_DIAGNOSTIC_MSG_LEN = 512
EXPECTED_BACKEND = "ad2-com"
EXPECTED_ARTIFACT_FORMAT = "an231e04-primary-ahf"
EXPECTED_AHF_FILENAME = "design.ahf"
EXPECTED_TARGET = "AN231E04"


@dataclasses.dataclass(frozen=True)
class CompiledAHF:
    """Verified compiled AHF output and matched compiler result."""

    path: Path
    receipt: dict[str, Any]


@dataclasses.dataclass
class CompileFailure(Exception):
    """Structured compiler or interop failure.

    Attributes:
        code: Machine-readable error category (e.g. `compiler_timeout`, `out_of_bounds`).
        message: Human-readable explanation of the failure.
        candidate_error: True for a validated circuit rejection eligible for job cleanup.
        receipt: Parsed `result.json` payload if the backend produced one before failing.
        worker_completed: Set for a validated backend error after normal worker
            exit. The recovery marker can be cleared while retaining job logs.
    """

    code: str
    message: str
    candidate_error: bool = False
    receipt: dict[str, Any] | None = None
    worker_completed: bool = False  # A correlated error receipt confirmed worker completion.

    def __str__(self) -> str:
        """Format the exception as `<code>: <message>`."""
        return f"{self.code}: {self.message}"


def _canonical_circuit_bytes(circuit: dict[str, Any]) -> bytes:
    """Serialize a circuit dictionary into deterministic, sorted ASCII JSON bytes.

    Rejects non-dict roots and NaN/Infinity floats so identical circuits always
    produce the exact same SHA-256 digest across runs.
    """
    if not isinstance(circuit, dict):
        raise ValueError("circuit must be a JSON object")
    try:
        rendered = json.dumps(
            circuit,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"circuit contains non-serializable or non-finite data: {exc}") from exc
    return rendered.encode("utf-8")


def make_request(circuit: dict[str, Any], *, profile_id: str) -> dict[str, Any]:
    """Build a canonical compiler `request.json` payload from a validated circuit.

    Assigns a fresh UUID `request_id` and embeds the SHA-256 hash of the canonical
    circuit JSON so `verify_export()` can detect stale or mismatched receipts.
    """
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("profile_id must be a non-empty string")
    canonical_bytes = _canonical_circuit_bytes(circuit)
    canonical_circuit = json.loads(canonical_bytes.decode("utf-8"))
    digest = hashlib.sha256(canonical_bytes).hexdigest()
    return {
        "schema_version": 1,
        "request_id": str(uuid.uuid4()),
        "profile_id": profile_id,
        "target": EXPECTED_TARGET,
        "circuit_sha256": digest,
        "circuit": canonical_circuit,
    }


def windows_path(path: Path) -> str:
    """Translate an existing WSL path into a Windows drive path via `wslpath -w`.

    Resolves symlinks strictly before calling `wslpath` and verifies that the
    returned string starts with a valid Windows drive prefix (e.g. `C:\\...`).
    """
    try:
        resolved = Path(path).resolve(strict=True)
    except OSError as exc:
        raise CompileFailure("interop_path", f"Path does not exist: {path}") from exc

    try:
        proc = subprocess.run(
            ["wslpath", "-w", str(resolved)],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CompileFailure("interop_path", f"wslpath failed for {resolved}: {exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise CompileFailure("interop_path", f"wslpath exited {proc.returncode}: {detail}")

    win_str = proc.stdout.strip()
    if len(win_str) < 3 or win_str[1] != ":" or win_str[2] not in ("\\", "/"):
        raise CompileFailure("interop_path", f"Invalid Windows drive path returned: {win_str!r}")
    return win_str


def _read_bounded_regular_file(path: Path, *, max_bytes: int, label: str, code: str) -> bytes:
    """Read a regular, non-symlink file up to `max_bytes` or raise `CompileFailure`."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise CompileFailure(code, f"Missing {label}: {path.name}") from exc

    # Reject symlinks, directories, FIFOs, and oversized files before reading.
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise CompileFailure(code, f"{label} is not a regular file: {path.name}")
    if st.st_size > max_bytes:
        raise CompileFailure(code, f"{label} exceeds {max_bytes} bytes ({st.st_size} bytes)")

    with path.open("rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise CompileFailure(code, f"{label} exceeds {max_bytes} bytes")
    return data


def _sanitize_diagnostics(raw_diags: Any) -> list[dict[str, Any]]:
    """Validate and bound diagnostic entries returned in `result.json`."""
    if not isinstance(raw_diags, list):
        raise CompileFailure("malformed_receipt", "diagnostics must be a list")
    cleaned: list[dict[str, Any]] = []
    for entry in raw_diags[:MAX_DIAGNOSTICS]:
        if not isinstance(entry, dict):
            raise CompileFailure("malformed_receipt", "diagnostic entry must be an object")
        code = str(entry.get("code") or "compiler_error")[:64]
        msg = str(entry.get("message") or "")[:MAX_DIAGNOSTIC_MSG_LEN]
        path_val = entry.get("path")
        cleaned.append(
            {
                "code": code,
                "message": msg,
                "path": str(path_val) if path_val is not None else None,
            }
        )
    return cleaned


def verify_export(
    job_dir: Path,
    request: dict[str, Any],
    *,
    expected_build: str,
) -> tuple[dict[str, Any], bytes]:
    """Validate `result.json` and `design.ahf` in `job_dir` after normal compiler exit.

    Checks schema version, request/circuit/profile binding, AD2 backend/build
    identity, receipt status (`ok` vs `rejected` vs `error`), AHF byte count,
    SHA-256 integrity, and structural AHF decoding via `read_ahf()`.
    """
    # 1. Read and parse the bounded result.json receipt.
    result_path = job_dir / "result.json"
    raw_receipt = _read_bounded_regular_file(
        result_path, max_bytes=MAX_RECEIPT_BYTES, label="result.json", code="malformed_receipt"
    )
    try:
        receipt = json.loads(raw_receipt.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CompileFailure("malformed_receipt", f"Invalid result.json encoding/JSON: {exc}") from exc

    if not isinstance(receipt, dict):
        raise CompileFailure("malformed_receipt", "result.json root must be a JSON object")

    # 2. Verify receipt correlation IDs and compiler backend/build metadata.
    if receipt.get("schema_version") != 1:
        raise CompileFailure("malformed_receipt", "Unsupported result.json schema_version")
    if receipt.get("request_id") != request.get("request_id"):
        raise CompileFailure("stale_receipt", "result.json request_id does not match request")
    if receipt.get("circuit_sha256") != request.get("circuit_sha256"):
        raise CompileFailure("stale_receipt", "result.json circuit_sha256 does not match request")
    if receipt.get("profile_id") != request.get("profile_id"):
        raise CompileFailure("stale_receipt", "result.json profile_id does not match request")

    backend = receipt.get("backend")
    if backend != EXPECTED_BACKEND:
        raise CompileFailure(
            "invalid_backend",
            f"Unsupported compiler backend {backend!r}; expected {EXPECTED_BACKEND!r}",
            receipt=receipt,
        )

    build = receipt.get("build")
    if not isinstance(build, str) or build != expected_build:
        raise CompileFailure(
            "build_mismatch",
            f"Compiler build {build!r} does not match expected {expected_build!r}",
            receipt=receipt,
        )

    # 3. Inspect compilation status and distinguish candidate rejections from backend faults.
    diagnostics = _sanitize_diagnostics(receipt.get("diagnostics", []))
    receipt["diagnostics"] = diagnostics

    status = receipt.get("status")
    if status == "rejected":
        primary = diagnostics[0] if diagnostics else {"code": "candidate_rejected", "message": "Candidate rejected by compiler"}
        raise CompileFailure(
            code=primary["code"],
            message=primary["message"],
            candidate_error=True,
            receipt=receipt,
        )
    if status == "error":
        primary = diagnostics[0] if diagnostics else {"code": "compiler_error", "message": "Compiler backend error"}
        raise CompileFailure(
            code=primary["code"],
            message=primary["message"],
            candidate_error=False,
            receipt=receipt,
            worker_completed=True,
        )
    if status != "ok":
        raise CompileFailure("malformed_receipt", f"Unknown receipt status: {status!r}", receipt=receipt)

    # 4. Validate artifact metadata fields declared in the `ok` receipt.
    artifact = receipt.get("artifact")
    if not isinstance(artifact, dict):
        raise CompileFailure("malformed_receipt", "Missing artifact metadata in ok receipt", receipt=receipt)
    if artifact.get("format") != EXPECTED_ARTIFACT_FORMAT:
        raise CompileFailure("malformed_receipt", f"Unexpected artifact format: {artifact.get('format')!r}", receipt=receipt)
    if artifact.get("filename") != EXPECTED_AHF_FILENAME:
        raise CompileFailure("malformed_receipt", f"Unexpected artifact filename: {artifact.get('filename')!r}", receipt=receipt)

    expected_bytes = artifact.get("byte_count")
    expected_sha = artifact.get("sha256")
    if isinstance(expected_bytes, bool) or not isinstance(expected_bytes, int) or expected_bytes <= 0:
        raise CompileFailure("malformed_receipt", "Invalid artifact byte_count", receipt=receipt)
    if not isinstance(expected_sha, str) or len(expected_sha) != 64:
        raise CompileFailure("malformed_receipt", "Invalid artifact sha256", receipt=receipt)

    # 5. Ensure design.ahf resides inside job_dir and matches exact byte length and SHA-256.
    ahf_path = job_dir / EXPECTED_AHF_FILENAME
    try:
        resolved_job = job_dir.resolve(strict=True)
        resolved_ahf = ahf_path.resolve(strict=True)
        resolved_ahf.relative_to(resolved_job)
    except (OSError, ValueError) as exc:
        raise CompileFailure("artifact_invalid", "design.ahf missing or escapes job directory", receipt=receipt) from exc

    ahf_bytes = _read_bounded_regular_file(
        ahf_path, max_bytes=MAX_AHF_FILE_BYTES, label="design.ahf", code="artifact_invalid"
    )
    if len(ahf_bytes) != expected_bytes:
        raise CompileFailure(
            "artifact_mismatch",
            f"design.ahf size {len(ahf_bytes)} != receipt byte_count {expected_bytes}",
            receipt=receipt,
        )

    actual_sha = hashlib.sha256(ahf_bytes).hexdigest()
    if actual_sha != expected_sha.lower():
        raise CompileFailure(
            "artifact_mismatch",
            f"design.ahf sha256 {actual_sha} != receipt sha256 {expected_sha.lower()}",
            receipt=receipt,
        )

    # 6. Parse the AHF bitstream to confirm valid AN231E04 framing and transfer size limits.
    try:
        decoded_config = read_ahf(ahf_path)
    except AHFError as exc:
        raise CompileFailure("artifact_invalid", f"AHF validation failed: {exc}", receipt=receipt) from exc

    if len(decoded_config) > MAX_TRANSFER_BYTES:
        raise CompileFailure(
            "artifact_oversize",
            f"Decoded AHF payload {len(decoded_config)} exceeds {MAX_TRANSFER_BYTES} bytes",
            receipt=receipt,
        )

    return receipt, ahf_bytes


def _default_state_dir() -> Path:
    """Return the XDG state directory used for compiler lock and recovery markers."""
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return base / "embedded-arena" / "analog-demo"


@contextlib.contextmanager
def _exclusive_compiler_lock(lock_path: Path):
    """Serialize AD2 COM compiler invocations across processes using `fcntl.flock`."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _atomic_write_bytes(destination: Path, data: bytes) -> None:
    """Write `data` to a temporary file, fsync, and atomically replace `destination`."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=str(destination.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, destination)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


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
    state_dir: Path | None = None,
) -> CompiledAHF:
    """Compile a canonical request via Windows PowerShell + AD2 COM and publish `design.ahf`.

    Serializes access to AnadigmDesigner2 COM, guards against unclean prior runs
    via `recovery-required.json`, executes `compile_an231e04.ps1` inside a temporary
    job directory under `job_root`, verifies the exported `.ahf` artifact, and
    publishes it atomically to `destination`.

    Args:
        request: Circuit snapshot with its digest, profile and request identity.
        job_root: Windows-accessible parent for isolated job directories.
        script: Windows worker script launched by the host.
        profile_path: Host calibration file staged alongside the request.
        powershell: Executable used to launch the worker.
        expected_build: AD2 build required in the receipt.
        destination: Final host path for the verified ASCII AHF.
        timeout_s: Maximum worker wait in seconds.
        state_dir: Optional override for the compiler lock and recovery marker.

    Returns:
        CompiledAHF linking the published file and its validated receipt.

    Raises:
        CompileFailure: Setup, worker execution or artifact validation failed.
    """
    # 1. Verify required host-side compiler script, profile, and PowerShell binary exist.
    if not script.is_file():
        raise CompileFailure("setup_error", f"Compiler script not found: {script}")
    if not profile_path.is_file():
        raise CompileFailure("setup_error", f"Profile file not found: {profile_path}")
    if not powershell.is_file():
        raise CompileFailure("setup_error", f"PowerShell binary not found: {powershell}")

    state_root = state_dir or _default_state_dir()
    lock_path = state_root / "compiler.lock"
    recovery_marker = state_root / "recovery-required.json"  # Cross-run guard persisted before worker launch.

    # 2. Acquire exclusive compiler lock and refuse to run if an unrecovered crash marker exists.
    with _exclusive_compiler_lock(lock_path):
        # The file lock ends with its process. This marker survives interrupted Windows jobs.
        if recovery_marker.exists():
            raise CompileFailure(
                "recovery_required",
                f"Outstanding compiler recovery marker present at {recovery_marker}",
            )

        # 3. Create an isolated NTFS job directory and stage request.json + profile.json.
        job_root.mkdir(parents=True, exist_ok=True)
        job_dir = Path(tempfile.mkdtemp(prefix=f"ad2job_{request['request_id']}_", dir=str(job_root)))
        cleanup_job = False

        try:
            req_path = job_dir / "request.json"
            prof_copy = job_dir / "profile.json"
            req_path.write_text(
                json.dumps(request, indent=2, ensure_ascii=True, allow_nan=False),
                encoding="utf-8",
            )
            shutil.copyfile(profile_path, prof_copy)

            # Translate WSL paths into native Windows paths for PowerShell arguments.
            script_win = windows_path(script)
            job_win = windows_path(job_dir)
            profile_win = windows_path(prof_copy)
            ps_win = windows_path(powershell)

            # 4. Write recovery-required.json before launching AD2 COM; cleared only on clean exit.
            marker_payload = {
                "request_id": request.get("request_id"),
                "job_dir": str(job_dir),
                "job_dir_win": job_win,
                "started_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            }
            _atomic_write_bytes(
                recovery_marker,
                json.dumps(marker_payload, indent=2).encode("utf-8"),
            )

            # 5. Invoke the PowerShell AD2 COM compiler worker with stdout/stderr capture and timeout.
            stdout_log = job_dir / "stdout.log"
            stderr_log = job_dir / "stderr.log"
            with stdout_log.open("wb") as out_fh, stderr_log.open("wb") as err_fh:
                try:
                    proc = subprocess.run(
                        [
                            str(powershell),
                            "-NoProfile",
                            "-NonInteractive",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            script_win,
                            job_win,
                            profile_win,
                        ],
                        cwd=str(job_dir),
                        stdin=subprocess.DEVNULL,
                        stdout=out_fh,
                        stderr=err_fh,
                        shell=False,
                        timeout=timeout_s,
                        check=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    # A host timeout leaves Windows COM ownership uncertain. Only
                    # attach a wrapper PID correlated with this request to aid recovery.
                    # Keep the original marker if the worker did not publish its identity.
                    with contextlib.suppress(OSError, ValueError, CompileFailure):
                        raw = _read_bounded_regular_file(
                            job_dir / "process.json", max_bytes=MAX_RECEIPT_BYTES,
                            label="process.json", code="malformed_process",
                        )
                        process = json.loads(raw)
                        if (isinstance(process, dict)
                                and process.get("request_id") == request["request_id"]
                                and type(process.get("wrapper_pid")) is int):
                            marker_payload["pid"] = process["wrapper_pid"]
                            _atomic_write_bytes(recovery_marker, json.dumps(marker_payload).encode())
                    raise CompileFailure(
                        "compiler_timeout",
                        f"AD2 compiler timed out after {timeout_s}s (recovery marker retained)",
                    ) from exc
                except OSError as exc:
                    raise CompileFailure(
                        "interop_exec",
                        f"Failed to launch PowerShell compiler ({ps_win}): {exc}",
                    ) from exc

            if proc.returncode != 0:
                raise CompileFailure(
                    "compiler_nonzero_exit",
                    f"Compiler exited with status {proc.returncode} (recovery marker retained)",
                )

            # 6. Verify result.json + design.ahf, publish the output file, and clear recovery state.
            receipt, ahf_bytes = verify_export(job_dir, request, expected_build=expected_build)
            _atomic_write_bytes(destination, ahf_bytes)
            with contextlib.suppress(OSError):
                recovery_marker.unlink()
            cleanup_job = True
            return CompiledAHF(path=destination, receipt=receipt)

        except CompileFailure as exc:
            # Only a matching, validated worker response after zero exit confirms cleanup.
            # A completed backend error retains logs even when the recovery gate can reopen.
            if (exc.candidate_error or exc.worker_completed) and exc.receipt is not None:
                with contextlib.suppress(OSError):
                    recovery_marker.unlink()
                cleanup_job = exc.candidate_error  # Keep backend error logs for diagnosis.
            raise
        finally:
            # Remove temporary job artifacts if compilation succeeded or rejected cleanly;
            # retain job_dir on crashes/timeouts for post-mortem inspection.
            if cleanup_job:
                shutil.rmtree(job_dir, ignore_errors=True)


def check_environment() -> None:
    """Check worker paths and recovery state without launching Designer.

    A missing environment key raises KeyError. Invalid paths or a pending
    recovery marker raise RuntimeError before a model client is created."""
    for key in ("ANALOG_DEMO_PS", "ANALOG_DEMO_SCRIPT"):
        if not Path(os.environ[key]).is_file():
            raise RuntimeError(f"{key} must point to an existing file")
    root = os.environ["ANALOG_DEMO_JOB_ROOT"]
    if not root or not Path(root).is_dir():
        raise RuntimeError("ANALOG_DEMO_JOB_ROOT must point to a directory")
    if (_default_state_dir() / "recovery-required.json").exists():
        raise RuntimeError("Compiler recovery is pending")


def ad2_processes() -> list[str]:
    """Return sorted AD0 and AD20 process snapshots from Windows PowerShell.

    Each row contains PID, UTC start ticks and a window-title flag. The
    timestamp distinguishes PID reuse. A timeout or failed invocation
    propagates to the check because process ownership remains uncertain."""
    reply = subprocess.check_output(
        [
            os.environ["ANALOG_DEMO_PS"],
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            (
                "@(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue) | "
                'ForEach-Object { "{0} {1} {2}" -f $_.Id,$_.StartTime.ToUniversalTime().Ticks,'
                "[bool]$_.MainWindowTitle }"
            ),
        ],
        text=True,
        timeout=10,
    )
    return sorted(reply.splitlines())
