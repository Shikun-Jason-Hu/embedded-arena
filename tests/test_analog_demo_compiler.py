# File: test_analog_demo_compiler.py
# Purpose: Exercise compiler receipts, recovery paths and the simulated COM bridge.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Offline unit tests for the AD2 COM wrapper and WSL-to-Windows compiler."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pytest

from embedded_arena.hardware.analog.ad2_wrapper import AD2ComError, AD2ComWrapper
from embedded_arena.hardware.analog.compiler import (
    CompileFailure,
    compile_circuit,
    make_request,
    verify_export,
    windows_path,
)

EXPECTED_BUILD = "AnadigmDesigner2 2.8.0.10"
FIXTURES = Path(__file__).resolve().parents[1] / "data" / "analog"

# Parser fixture only. These bytes were never compiled by AD2.
SAMPLE_AHF_BYTES = bytes.fromhex("00 00 00 00 00 D5 B7 20 01 00 01 C1 2A 00")
SAMPLE_AHF_TEXT = ("\r\n".join(f"{b:02X}" for b in SAMPLE_AHF_BYTES) + "\r\n").encode("ascii")


def sample_circuit(frequency: float = 100.0, gain: float = 0.5) -> dict:
    """Build a fixed-topology request fixture with adjustable frequency and gain."""
    return {
        "schema_version": 1,
        "modules": [
            {"id": "osc", "type": "DEMO_OSCILLATOR", "params": {"frequency_setting": frequency}},
            {"id": "amp", "type": "DEMO_AMPLIFIER", "params": {"gain_setting": gain}},
        ],
        "connections": [
            {"from": "osc.out", "to": "amp.in"},
            {"from": "amp.out", "to": "output.in"},
        ],
    }


def make_receipt(
    request: dict,
    *,
    ahf_bytes: bytes = SAMPLE_AHF_TEXT,
    status: str = "ok",
    build: str = EXPECTED_BUILD,
    diagnostics: list[dict] | None = None,
    **overrides,
) -> dict:
    """Return a worker response tied to request and artifact bytes with configurable status,
    build and diagnostics.
    """
    receipt: dict = {
        "schema_version": 1,
        "request_id": request["request_id"],
        "circuit_sha256": request["circuit_sha256"],
        "profile_id": request["profile_id"],
        "status": status,
        "backend": "ad2-com",
        "build": build,
        "diagnostics": diagnostics or [],
        **overrides,
    }
    if status == "ok":
        receipt["artifact"] = {
            "format": "an231e04-primary-ahf",
            "filename": "design.ahf",
            "byte_count": len(ahf_bytes),
            "sha256": hashlib.sha256(ahf_bytes).hexdigest(),
        }
    return receipt


@pytest.fixture
def request_data():
    """Return a fresh request identity for each compiler test."""
    circuit = json.loads((FIXTURES / "oscillator-demo-buggy.json").read_text())
    return make_request(circuit, profile_id="an231e04-osc-demo-v1")


def write_result(job, request, *, ahf=SAMPLE_AHF_TEXT, status="ok", **fields):
    """Stage simulated worker files in job and return the receipt with any field overrides."""
    receipt = make_receipt(request, ahf_bytes=ahf, status=status, **fields)
    if status == "ok":
        (job / "design.ahf").write_bytes(ahf)
    (job / "result.json").write_text(json.dumps(receipt), encoding="utf-8")
    return receipt


def test_accepts_valid_receipt_and_ahf(tmp_path, request_data):
    """Accept a correlated receipt with a matching AHF export."""
    receipt = write_result(tmp_path, request_data)
    parsed, raw = verify_export(tmp_path, request_data, expected_build=EXPECTED_BUILD)
    assert parsed == receipt
    assert raw == SAMPLE_AHF_TEXT


def test_request_snapshot_and_digest(request_data):
    """Keep the request digest tied to the original circuit after mutation."""
    circuit = request_data["circuit"]
    reordered = dict(reversed(list(circuit.items())))
    reordered["modules"] = [dict(reversed(list(module.items()))) for module in circuit["modules"]]
    retry = make_request(reordered, profile_id=request_data["profile_id"])
    assert retry["profile_id"] == request_data["profile_id"]
    assert retry["request_id"] != request_data["request_id"]
    assert retry["circuit_sha256"] == request_data["circuit_sha256"]
    reference = json.loads((FIXTURES / "oscillator-demo-reference.json").read_text())
    assert (
        make_request(reference, profile_id=retry["profile_id"])["circuit_sha256"]
        != retry["circuit_sha256"]
    )
    circuit["modules"][0]["params"]["frequency_setting"] = float("nan")
    assert retry["circuit"]["modules"][0]["params"]["frequency_setting"] == 80
    with pytest.raises(ValueError):
        make_request(circuit, profile_id=retry["profile_id"])


def test_windows_path_passes_spaces_as_one_argument(tmp_path):
    """Pass paths containing spaces to wslpath as a single argument."""
    path = tmp_path / "job with spaces"
    path.mkdir()
    with patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, stdout="C:\\job with spaces\r\n"),
    ) as run:
        assert windows_path(path) == "C:\\job with spaces"
        assert run.call_args.args[0] == ["wslpath", "-w", str(path)]
        run.return_value.stdout = "\\\\wsl.localhost\\Ubuntu"
        with pytest.raises(CompileFailure, match="Windows drive"):
            windows_path(path)
        run.side_effect = subprocess.TimeoutExpired("wslpath", 5)
        with pytest.raises(CompileFailure, match="timed out") as timeout:
            windows_path(path)
        assert timeout.value.code == "interop_path"
    with pytest.raises(CompileFailure, match="does not exist") as missing:
        windows_path(path / "missing")
    assert missing.value.code == "interop_path"


@pytest.mark.parametrize(
    "field,value,code,has_receipt",
    [
        ("backend", "mock", "invalid_backend", True),
        ("request_id", "stale", "stale_receipt", False),
        ("circuit_sha256", "different", "stale_receipt", False),
        ("build", "unknown", "build_mismatch", True),
        ("profile_id", "wrong", "stale_receipt", False),
    ],
)
def test_rejects_mismatched_receipt(tmp_path, request_data, field, value, code, has_receipt):
    """Check the failure code and receipt retention for each mismatched field."""
    receipt = write_result(tmp_path, request_data, **{field: value})
    with pytest.raises(CompileFailure) as error:
        verify_export(tmp_path, request_data, expected_build=EXPECTED_BUILD)
    assert error.value.code == code
    assert not error.value.candidate_error
    assert error.value.receipt == (receipt if has_receipt else None)


@pytest.mark.parametrize(
    "mode,code",
    [
        ("missing", "artifact_invalid"),
        ("changed", "artifact_mismatch"),
        ("changed_size", "artifact_mismatch"),
        ("symlink", "artifact_invalid"),
        ("invalid", "artifact_invalid"),
        ("spi_limit", "artifact_oversize"),
        ("ascii_limit", "artifact_invalid"),
    ],
)
def test_rejects_invalid_artifacts(tmp_path, request_data, mode, code):
    """Reject missing, malformed or inconsistent compiler exports."""
    data = {
        "invalid": b"FF\r\nFF\r\nFF\r\n",
        "spi_limit": SAMPLE_AHF_TEXT + b"01\n" * 4096,
        "ascii_limit": SAMPLE_AHF_TEXT + b"01\r\n" * 4096,
    }.get(mode, SAMPLE_AHF_TEXT)
    write_result(tmp_path, request_data, ahf=data)
    design = tmp_path / "design.ahf"
    if mode == "changed":
        design.write_bytes(SAMPLE_AHF_TEXT[:-4] + b"04\r\n")
    if mode == "changed_size":
        design.write_bytes(SAMPLE_AHF_TEXT + b"04\r\n")
    if mode in ("missing", "symlink"):
        design.unlink()
    if mode == "symlink":
        other = tmp_path / "other.ahf"
        other.write_bytes(SAMPLE_AHF_TEXT)
        design.symlink_to(other)
    with pytest.raises(CompileFailure) as error:
        verify_export(tmp_path, request_data, expected_build=EXPECTED_BUILD)
    assert error.value.code == code
    assert not error.value.candidate_error


@pytest.mark.parametrize(
    "outcome", ["ok", "rejected", "error", "timeout", "nonzero", "bad_receipt"]
)
def test_compile_lifecycle(tmp_path, monkeypatch, request_data, outcome):
    """Check publication, recovery markers and retained files across simulated worker
    outcomes.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    script = tmp_path / "compiler with spaces.ps1"
    script.touch()
    marker = tmp_path / "state/embedded-arena/analog-demo/recovery-required.json"
    destination = tmp_path / "design.ahf"
    job_root = tmp_path / "jobs"

    # Model the worker at the subprocess boundary while retaining host file validation.
    def native_process(args, **kwargs):
        """Inspect the intercepted process arguments and simulate the selected worker
        outcome, including timeouts.
        """
        job = Path(kwargs["cwd"])
        assert args == [
            str(script),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            "C:\\compiler with spaces.ps1",
            f"C:\\{job.name}",
            "C:\\profile.json",
        ]
        assert kwargs["shell"] is False
        assert marker.exists()
        assert json.loads((job / "request.json").read_text()) == request_data
        assert (job / "profile.json").read_bytes() == profile.read_bytes()
        if outcome == "timeout":
            (job / "process.json").write_text(
                json.dumps(
                    {
                        "wrapper_pid": 42,
                        "started_at_utc": "2026-12-11T16:00:00Z",
                        "request_id": request_data["request_id"],
                    }
                )
            )
            raise subprocess.TimeoutExpired(args, 60)
        if outcome == "nonzero":
            return subprocess.CompletedProcess(args, 1)
        if outcome != "bad_receipt":
            write_result(
                job,
                request_data,
                status=outcome,
                diagnostics=[
                    {
                        "code": "candidate_invalid",
                        "message": "Invalid route",
                        "path": "/connections/0",
                    }
                ]
                if outcome == "rejected"
                else [{"code": "com_or_runtime_error", "message": "COM failure", "path": None}]
                if outcome == "error"
                else [],
            )
        return subprocess.CompletedProcess(args, 0)

    profile = FIXTURES / "oscillator-demo-profile.json"
    options = {
        "job_root": job_root,
        "script": script,
        "profile_path": profile,
        "powershell": script,
        "expected_build": EXPECTED_BUILD,
        "destination": destination,
    }
    module = "embedded_arena.hardware.analog.compiler"
    with (
        patch(module + ".windows_path", side_effect=lambda path: "C:\\" + path.name),
        patch("subprocess.run", side_effect=native_process) as run,
    ):
        if outcome == "ok":
            compiled = compile_circuit(request_data, **options)
            assert compiled.path == destination
            assert destination.read_bytes() == SAMPLE_AHF_TEXT
            assert compiled.receipt["request_id"] == request_data["request_id"]
        else:
            with pytest.raises(CompileFailure) as error:
                compile_circuit(request_data, **options)
            assert error.value.candidate_error is (outcome == "rejected")
            assert (
                error.value.code
                == {
                    "rejected": "candidate_invalid",
                    "error": "com_or_runtime_error",
                    "timeout": "compiler_timeout",
                    "nonzero": "compiler_nonzero_exit",
                    "bad_receipt": "malformed_receipt",
                }[outcome]
            )
            if outcome == "rejected":
                assert error.value.message == "Invalid route"
                assert error.value.receipt["diagnostics"][0]["path"] == "/connections/0"
            assert not destination.exists()
        assert run.call_count == 1
        if outcome == "timeout":
            assert marker.exists()
            assert len(list(job_root.iterdir())) == 1
            assert json.loads(marker.read_text())["request_id"] == request_data["request_id"]
        if outcome in ("ok", "rejected"):
            assert list(job_root.iterdir()) == []
        # A valid error receipt with zero exit indicates normal worker cleanup.
        assert marker.exists() is (outcome in ("timeout", "nonzero", "bad_receipt"))
        if marker.exists():
            with pytest.raises(CompileFailure) as error:
                compile_circuit(request_data, **options)
            assert error.value.code == "recovery_required"
        assert run.call_count == 1
        if outcome == "timeout":
            assert json.loads(marker.read_text()).get("pid") == 42


def test_missing_prerequisites_raise_setup_error(tmp_path, request_data):
    """Reject incomplete worker setup before attempting a real compile."""
    with pytest.raises(CompileFailure) as error:
        compile_circuit(
            request_data,
            job_root=tmp_path / "jobs",
            script=tmp_path / "missing.ps1",
            profile_path=FIXTURES / "oscillator-demo-profile.json",
            powershell=tmp_path / "powershell.exe",
            expected_build=EXPECTED_BUILD,
            destination=tmp_path / "out.ahf",
            state_dir=tmp_path / "state",
        )
    assert error.value.code == "setup_error"


class _FakeServerStdin:
    """Feed newline-delimited commands to the fake worker and track client closure."""
    def __init__(self, proc: _FakeServerProc) -> None:
        """Bind the input stream to proc without starting a subprocess."""
        self._proc = proc
        self.closed = False

    def write(self, data: str) -> int:
        """Decode each nonempty line of data and return the character count accepted."""
        for line in data.splitlines():
            if line.strip():
                self._proc._handle_command(json.loads(line))
        return len(data)

    def flush(self) -> None:
        """Accept flush calls because writes already dispatch synchronously."""
        pass

    def close(self) -> None:
        """Signal EOF to the simulated client by closing the reply pipe once."""
        if not self.closed:
            self.closed = True
            self._proc._close_pipes()


class _FakeServerProc:
    """Emulate the PowerShell session using local pipes. Track commands and process state
    while allowing a selected operation to hang.
    """
    def __init__(
        self,
        *,
        export_target: Path,
        overrides: dict[str, dict] | None = None,
        hang_op: str | None = None,
    ) -> None:
        """Open selectable reply pipes and retain the export target, response overrides and
        optional stalled operation.
        """
        self.export_target = export_target
        self.overrides = overrides or {}
        self.hang_op = hang_op
        self.commands: list[dict] = []
        self.returncode: int | None = None
        self.killed = False

        # Use real pipe descriptors so the wrapper's select timeout is exercised offline.
        r_out, w_out = os.pipe()
        r_err, w_err = os.pipe()
        os.close(w_err)
        self.stdout = os.fdopen(r_out, "r", encoding="utf-8")
        self._reply_writer = os.fdopen(w_out, "w", encoding="utf-8", buffering=1)
        self.stderr = os.fdopen(r_err, "r", encoding="utf-8")
        self.stdin = _FakeServerStdin(self)

    def _handle_command(self, cmd: dict) -> None:
        """Record cmd and emit its simulated RPC reply unless the operation is configured to
        stall.
        """
        self.commands.append(cmd)
        op = cmd["op"]
        if op == self.hang_op:
            return

        if op in self.overrides:
            resp = self.overrides[op]
        elif op == "Add_cam":
            resp = {"ok": True, "result": cmd.get("alias") or cmd["cam_name"], "error": None}
        elif op == "Set_parameter":
            resp = {"ok": True, "result": cmd["value"], "error": None}
        elif op == "Export_ahf":
            self.export_target.parent.mkdir(parents=True, exist_ok=True)
            self.export_target.write_bytes(SAMPLE_AHF_TEXT)
            resp = {"ok": True, "result": True, "error": None}
        elif op == "Close":
            resp = {"ok": True, "result": True, "error": None}
            self.returncode = 0
        else:
            resp = {"ok": True, "result": True, "error": None}

        if not self._reply_writer.closed:
            self._reply_writer.write(json.dumps(resp) + "\n")
            self._reply_writer.flush()

    def _close_pipes(self) -> None:
        """Close the reply writer so pending reads can observe EOF."""
        if not self._reply_writer.closed:
            self._reply_writer.close()

    def poll(self) -> int | None:
        """Return the simulated exit code or None while the worker is running."""
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        """Complete a running fake immediately and return its exit code without waiting for
        timeout.
        """
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self) -> None:
        """Record a forced exit and release the reply writer."""
        self.killed = True
        self.returncode = -9
        self._close_pipes()


class AD2ComWrapperTests(TestCase):
    """Exercise wrapper RPC, coercion and timeout handling without Windows COM."""
    def setUp(self):
        """Prepare temporary files for an isolated wrapper session."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ps_bin = self.root / "powershell.exe"
        self.server_ps1 = self.root / "ad2_session_server.ps1"
        self.ps_bin.write_text("mock", encoding="utf-8")
        self.server_ps1.write_text("# mock server", encoding="utf-8")

    def test_missing_server_script_raises_error(self):
        """Report a missing bridge script before opening the session."""
        wrapper = AD2ComWrapper(
            powershell_bin=str(self.ps_bin),
            server_script=str(self.root / "missing.ps1"),
        )
        with self.assertRaises(AD2ComError):
            wrapper.Connect()

    def test_full_session_workflow_and_clean_close(self):
        """Exercise design creation through export and orderly RPC shutdown."""
        ahf_out = self.root / "custom.ahf"
        fake_proc = _FakeServerProc(export_target=ahf_out)

        with (
            patch("sys.platform", "linux"),
            patch.object(
                AD2ComWrapper, "_to_windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"
            ),
            patch("subprocess.Popen", return_value=fake_proc),
            AD2ComWrapper(
                powershell_bin=str(self.ps_bin),
                server_script=str(self.server_ps1),
                rpc_timeout=1.0,
            ) as ad2,
        ):
            ad2.Create_design()
            ad2.Create_chip(9)
            osc = ad2.Add_cam("AnadigmApex\\OscillatorSine", alias="osc")
            actual_fo = ad2.Set_parameter(osc, "Fo", 100.0)
            self.assertEqual(actual_fo, 100.0)
            ad2.Add_cam("AnadigmApex\\GainInv", alias="amp")
            self.assertTrue(ad2.Connect_wire("osc", "Out", "amp", "In"))
            exported = ad2.Export_ahf(ahf_out)

        self.assertEqual(exported, ahf_out)
        self.assertEqual(ahf_out.read_bytes(), SAMPLE_AHF_TEXT)
        self.assertEqual(
            [c["op"] for c in fake_proc.commands],
            [
                "Connect",
                "Create_design",
                "Create_chip",
                "Add_cam",
                "Set_parameter",
                "Add_cam",
                "Connect_wire",
                "Export_ahf",
                "Close",
            ],
        )
        self.assertTrue(fake_proc.stdin.closed)
        self.assertTrue(fake_proc.stdout.closed)
        self.assertTrue(fake_proc.stderr.closed)

    def test_rejects_coerced_parameter_and_rpc_timeout(self):
        """Reject silent parameter changes and terminate a stalled bridge."""
        ahf_out = self.root / "unused.ahf"
        coerced_proc = _FakeServerProc(
            export_target=ahf_out,
            overrides={"Set_parameter": {"ok": True, "result": 85.0, "error": None}},
        )

        with (
            patch("sys.platform", "linux"),
            patch.object(
                AD2ComWrapper, "_to_windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"
            ),
            patch("subprocess.Popen", return_value=coerced_proc),
        ):
            ad2 = AD2ComWrapper(
                powershell_bin=str(self.ps_bin),
                server_script=str(self.server_ps1),
                rpc_timeout=1.0,
            )
            ad2.Connect()
            with self.assertRaisesRegex(AD2ComError, "coerced"):
                ad2.Set_parameter("osc", "Fo", 80.0, tolerance=1e-6)
            ad2.Close()

        timeout_proc = _FakeServerProc(export_target=ahf_out, hang_op="Create_design")
        with (
            patch("sys.platform", "linux"),
            patch.object(
                AD2ComWrapper, "_to_windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"
            ),
            patch("subprocess.Popen", return_value=timeout_proc),
        ):
            ad2 = AD2ComWrapper(
                powershell_bin=str(self.ps_bin),
                server_script=str(self.server_ps1),
                rpc_timeout=0.05,
            )
            ad2.Connect()
            with self.assertRaisesRegex(AD2ComError, "timed out"):
                ad2.Create_design()
            self.assertTrue(timeout_proc.killed)
            ad2.Close()
