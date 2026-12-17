#!/usr/bin/env python3
# File: run_fpaa_oscillator.py
# Purpose: Compile and load an oscillator directly outside the Arena scoring loop.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Compile an oscillator circuit with AD2 and flash it to the PiKa FPAA HAT."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from embedded_arena.hardware.analog.compiler import compile_circuit, make_request
from embedded_arena.hardware.analog.fpaa.remote import RemotePiKaController


def default_worker_dir() -> Path:
    """Return the worker directory on drive C using the current platform's path syntax."""
    return Path(r"C:\ad2_worker") if os.name == "nt" else Path("/mnt/c/ad2_worker")


def default_powershell() -> Path:
    """Return the Windows PowerShell executable path for Windows or the WSL drive mount."""
    if os.name == "nt":
        return Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")
    return Path("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")


def sync_compiler_script(worker_dir: Path) -> Path:
    """Prepare worker_dir and its jobs folder, refresh the worker from the repository when
    available and return its path. Raise FileNotFoundError if neither copy exists.
    """
    worker_dir.mkdir(parents=True, exist_ok=True)
    (worker_dir / "jobs").mkdir(parents=True, exist_ok=True)
    src = REPO_ROOT / "scripts" / "windows" / "compile_an231e04.ps1"
    dst = worker_dir / "compile_an231e04.ps1"
    if src.is_file():
        shutil.copyfile(src, dst)
    if not dst.is_file():
        raise FileNotFoundError(f"Compiler script not found at {dst}")
    return dst


def main() -> int:
    """Compile the CLI-selected circuit, program the remote PiKa and optionally hold SSH
    open. Raise RuntimeError on inactive pins and return zero on success.
    """
    parser = argparse.ArgumentParser(
        description="Synthesize, compile, and flash the oscillator waveform onto the PiKa FPAA HAT."
    )
    parser.add_argument(
        "--mode",
        choices=("reference", "buggy"),
        default="reference",
        help="Built-in oscillator preset to run (default: reference).",
    )
    parser.add_argument(
        "--circuit",
        type=Path,
        default=None,
        help="Optional path to a custom circuit JSON (overrides --mode).",
    )
    parser.add_argument(
        "--frequency",
        type=float,
        default=None,
        help="Optional override for the oscillator module's frequency_setting.",
    )
    parser.add_argument("--pi-host", default="pika-pi", help="SSH host for Raspberry Pi 5 (default: pika-pi).")
    parser.add_argument(
        "--remote-python",
        default="/home/jason/.venv/bin/python",
        help="Remote Python interpreter on the Raspberry Pi.",
    )
    parser.add_argument("--worker-dir", type=Path, default=default_worker_dir())
    parser.add_argument("--powershell", type=Path, default=default_powershell())
    parser.add_argument(
        "--hold",
        action="store_true",
        help="Keep the RemotePiKaController session open until Ctrl+C.",
    )
    args = parser.parse_args()

    profile_path = REPO_ROOT / "data" / "analog" / "oscillator-demo-profile.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8"))

    circuit_path = args.circuit or (
        REPO_ROOT / "data" / "analog" / f"oscillator-demo-{args.mode}.json"
    )
    circuit = json.loads(circuit_path.read_text(encoding="utf-8"))

    # Override only the in-memory circuit before computing its request digest.
    if args.frequency is not None:
        for mod in circuit.get("modules", []):
            params = mod.get("params", {})
            if "frequency_setting" in params:
                params["frequency_setting"] = float(args.frequency)
                break

    osc_params = next(
        (m.get("params", {}) for m in circuit.get("modules", []) if "frequency_setting" in m.get("params", {})),
        {},
    )
    amp_params = next(
        (m.get("params", {}) for m in circuit.get("modules", []) if "gain_setting" in m.get("params", {})),
        {},
    )

    worker_dir: Path = args.worker_dir
    script_path = sync_compiler_script(worker_dir)
    ahf_dest = worker_dir / "active_fpaa_oscillator.ahf"
    # Avoid leaving an old output at the active path if compilation fails.
    if ahf_dest.exists():
        ahf_dest.unlink()

    print(f"[1/2] Compiling {circuit_path.name} (osc={osc_params}, amp={amp_params})...")
    t0 = time.perf_counter()
    req = make_request(circuit, profile_id=profile["profile_id"])
    compiled = compile_circuit(
        req,
        job_root=worker_dir / "jobs",
        script=script_path,
        profile_path=profile_path,
        powershell=args.powershell,
        expected_build=profile["ad2"]["build"],
        destination=ahf_dest,
    )
    elapsed = time.perf_counter() - t0
    art = compiled.receipt["artifact"]
    print(
        f"  Compiled OK in {elapsed:.2f}s -> {compiled.path} "
        f"({art['byte_count']} bytes, sha256={art['sha256'][:16]}...)"
    )

    # Report the Windows process count for diagnosis without terminating other sessions.
    remaining = subprocess.check_output(
        [
            str(args.powershell),
            "-NoProfile",
            "-Command",
            "@(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue).Count",
        ],
        text=True,
    ).strip()
    print(f"  Remaining AD0/AD20 processes: {remaining}")

    print(f"[2/2] Flashing bitstream to PiKa FPAA HAT on {args.pi_host}...")
    # Keep SSH open for the optional hold so the worker retains its board lock.
    with RemotePiKaController(args.pi_host, remote_python=args.remote_python, timeout=15) as pika:
        status = pika.load_configuration(compiled.path)
        status_dict = asdict(status)
        print(f"  FPAA Status: {status_dict}")
        if not (status.cfgflg_b and status.activate and status.err_b):
            raise RuntimeError(f"PiKa FPAA failed to activate: {status_dict}")

        print("  Live waveform active on J10 (FPAA0_O1P_TP), GND on Pi Pin 39.")
        if args.hold:
            print("  Holding session open (press Ctrl+C to disconnect)...")
            try:
                while True:
                    time.sleep(1.0)
            except KeyboardInterrupt:
                print("\n  Session closed.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())