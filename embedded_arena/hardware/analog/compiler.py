"""Direct WSL-to-Windows wrapper for scripts/windows/compile_an231e04.ps1."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .fpaa.ahf import read_ahf
from .fpaa.exceptions import AHFError

DEFAULT_POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
DEFAULT_WORKER_SCRIPT = "/mnt/c/ad2_worker/compile_an231e04.ps1"


class AD2CompilationError(RuntimeError):
    """WSL interop, receipt, or AnadigmDesigner2 COM runtime failure."""


@dataclass(frozen=True)
class CompileReceipt:
    """Structured result parsed from receipt.json written by compile_an231e04.ps1."""

    status: str  # "ok" or "rejected"
    code: str
    target: str
    profile_id: str | None
    finished_at_utc: str
    ahf_path: Path | None = None
    byte_count: int | None = None
    sha256: str | None = None
    ad2_saved: bool = False
    diagnostic: str | None = None
    process_info: dict[str, Any] | None = None


def compile_circuit(
    *,
    request_payload: dict[str, Any] | str | Path,
    profile_payload: dict[str, Any] | str | Path,
    local_output_ahf: str | Path,
    worker_script: str | Path = DEFAULT_WORKER_SCRIPT,
    powershell_bin: str | Path = DEFAULT_POWERSHELL,
    timeout: float = 45.0,
) -> CompileReceipt:
    """Invoke compile_an231e04.ps1 directly from WSL and validate the resulting AHF.

    Returns CompileReceipt when status is "ok" or "rejected" (candidate rejected by
    bounds, silent parameter coercion, or synthesis constraints). Raises
    AD2CompilationError on interop, hash, or COM infrastructure errors ("error").
    """
    ps_exe = _resolve_powershell(powershell_bin)
    script_wsl = Path(worker_script)
    if not script_wsl.is_file():
        raise AD2CompilationError(f"Windows worker script not found: {script_wsl}")

    win_temp_root = _get_windows_temp_wsl_path(ps_exe, timeout=min(timeout, 10.0))
    job_dir = win_temp_root / f"ad2job_{uuid.uuid4().hex}"
    job_dir.mkdir(parents=True, exist_ok=False)

    try:
        req_file = _materialize_json(request_payload, job_dir / "request.json")
        prof_file = _materialize_json(profile_payload, job_dir / "profile.json")
        _ = req_file  # staged inside job_dir for compile_an231e04.ps1

        win_script = _to_windows_path(script_wsl)
        win_job_dir = _to_windows_path(job_dir)
        win_prof_path = _to_windows_path(prof_file)

        worker_res = subprocess.run(
            [
                ps_exe,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                win_script,
                win_job_dir,
                win_prof_path,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

        receipt_file = job_dir / "receipt.json"
        if not receipt_file.is_file():
            detail = (worker_res.stderr or worker_res.stdout).strip()
            raise AD2CompilationError(
                f"Worker exited {worker_res.returncode} without writing receipt.json: {detail}"
            )

        receipt_data = json.loads(receipt_file.read_text(encoding="utf-8"))

        process_info: dict[str, Any] | None = None
        process_file = job_dir / "process.json"
        if process_file.is_file():
            process_info = json.loads(process_file.read_text(encoding="utf-8"))

        status = receipt_data.get("status")
        if status == "error":
            raise AD2CompilationError(
                f"AD2 worker error ({receipt_data.get('code')}): {receipt_data.get('diagnostic')}"
            )

        if status == "rejected":
            return CompileReceipt(
                status="rejected",
                code=str(receipt_data.get("code", "rejected")),
                target=str(receipt_data.get("target", "AN231E04")),
                profile_id=receipt_data.get("profile_id"),
                finished_at_utc=str(receipt_data.get("finished_at_utc", "")),
                diagnostic=receipt_data.get("diagnostic"),
                process_info=process_info,
            )

        if status != "ok" or worker_res.returncode != 0:
            raise AD2CompilationError(
                f"Unexpected receipt status={status!r} with exit={worker_res.returncode}: {receipt_data}"
            )

        ahf_name = str(receipt_data.get("ahf_file") or "circuit.ahf")
        staged_ahf = job_dir / ahf_name
        if not staged_ahf.is_file():
            raise AD2CompilationError(f"Worker reported status='ok' but {ahf_name} is missing.")

        ahf_bytes = staged_ahf.read_bytes()
        actual_sha256 = hashlib.sha256(ahf_bytes).hexdigest()
        expected_sha256 = str(receipt_data.get("sha256", "")).lower()
        if expected_sha256 and actual_sha256 != expected_sha256:
            raise AD2CompilationError(
                f"AHF SHA-256 mismatch: expected {expected_sha256}, got {actual_sha256}"
            )

        try:
            read_ahf(staged_ahf)
        except AHFError as exc:
            raise AD2CompilationError(f"Compiled AHF failed AN231E04 validation: {exc}") from exc

        output_ahf = Path(local_output_ahf)
        output_ahf.parent.mkdir(parents=True, exist_ok=True)
        output_ahf.write_bytes(ahf_bytes)

        return CompileReceipt(
            status="ok",
            code=str(receipt_data.get("code", "compiled")),
            target=str(receipt_data.get("target", "AN231E04")),
            profile_id=receipt_data.get("profile_id"),
            finished_at_utc=str(receipt_data.get("finished_at_utc", "")),
            ahf_path=output_ahf,
            byte_count=len(ahf_bytes),
            sha256=actual_sha256,
            ad2_saved=bool(receipt_data.get("ad2_saved", False)),
            process_info=process_info,
        )
    except subprocess.TimeoutExpired as exc:
        raise AD2CompilationError(f"AD2 compilation timed out after {timeout}s") from exc
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


def _resolve_powershell(powershell_bin: str | Path) -> str:
    candidate = Path(powershell_bin)
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(str(powershell_bin))
    if found:
        return found
    raise AD2CompilationError(f"Windows powershell.exe not found at {powershell_bin}")


def _get_windows_temp_wsl_path(ps_exe: str, *, timeout: float) -> Path:
    res = subprocess.run(
        [ps_exe, "-NoProfile", "-NonInteractive", "-Command", "[System.IO.Path]::GetTempPath()"],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise AD2CompilationError(f"Unable to query Windows %TEMP%: {res.stderr.strip()}")
    win_temp = res.stdout.strip().splitlines()[-1]
    wsl_res = subprocess.run(
        ["wslpath", "-u", win_temp],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    if wsl_res.returncode != 0 or not wsl_res.stdout.strip():
        raise AD2CompilationError(f"Failed to translate Windows temp path {win_temp!r}")
    return Path(wsl_res.stdout.strip())


def _to_windows_path(wsl_path: Path) -> str:
    res = subprocess.run(
        ["wslpath", "-w", str(wsl_path.resolve())],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise AD2CompilationError(f"Failed to translate WSL path {wsl_path} to Windows path")
    return res.stdout.strip()


def _materialize_json(source: dict[str, Any] | str | Path, dest: Path) -> Path:
    """Write a JSON dict or existing JSON file cleanly without UTF-8 BOM."""
    if isinstance(source, dict):
        dest.write_text(json.dumps(source, indent=2), encoding="utf-8")
        return dest
    src_path = Path(source)
    if not src_path.is_file():
        raise FileNotFoundError(f"JSON input file not found: {src_path}")
    text = src_path.read_text(encoding="utf-8-sig")
    dest.write_text(text, encoding="utf-8")
    return dest