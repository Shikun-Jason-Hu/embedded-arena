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

from embedded_arena.hardware.analog.ad2_wrapper import AD2ComError, AD2ComWrapper
from embedded_arena.hardware.analog.compiler import (
    CompileFailure,
    compile_circuit,
    make_request,
    verify_export,
)

EXPECTED_BUILD = "AnadigmDesigner2 2.8.0.10"
SAMPLE_AHF_BYTES = bytes.fromhex("00 00 00 00 00 D5 B7 20 01 00 01 C1 2A 00")
SAMPLE_AHF_TEXT = ("\r\n".join(f"{b:02X}" for b in SAMPLE_AHF_BYTES) + "\r\n").encode("ascii")


def sample_circuit(frequency: float = 100.0, gain: float = 0.5) -> dict:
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
) -> dict:
    receipt: dict = {
        "schema_version": 1,
        "request_id": request["request_id"],
        "circuit_sha256": request["circuit_sha256"],
        "profile_id": request["profile_id"],
        "status": status,
        "backend": "ad2-com",
        "build": build,
        "diagnostics": diagnostics or [],
    }
    if status == "ok":
        receipt["artifact"] = {
            "format": "an231e04-primary-ahf",
            "filename": "design.ahf",
            "byte_count": len(ahf_bytes),
            "sha256": hashlib.sha256(ahf_bytes).hexdigest(),
        }
    return receipt


class MakeRequestTests(TestCase):
    def test_canonical_sha256_is_invariant_to_key_order(self):
        c1 = sample_circuit(80.0, 1.25)
        c2 = {
            "connections": list(c1["connections"]),
            "modules": [
                {"params": {"frequency_setting": 80.0}, "type": "DEMO_OSCILLATOR", "id": "osc"},
                {"params": {"gain_setting": 1.25}, "type": "DEMO_AMPLIFIER", "id": "amp"},
            ],
            "schema_version": 1,
        }
        r1 = make_request(c1, profile_id="an231e04-osc-demo-v1")
        r2 = make_request(c2, profile_id="an231e04-osc-demo-v1")
        self.assertEqual(r1["circuit_sha256"], r2["circuit_sha256"])
        self.assertNotEqual(r1["request_id"], r2["request_id"])
        self.assertEqual(r1["profile_id"], "an231e04-osc-demo-v1")


class VerifyExportTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job_dir = Path(temp.name)
        self.request = make_request(sample_circuit(), profile_id="an231e04-osc-demo-v1")

    def write_job_files(self, receipt: dict, ahf_bytes: bytes | None = SAMPLE_AHF_TEXT) -> None:
        (self.job_dir / "result.json").write_text(json.dumps(receipt), encoding="utf-8")
        if ahf_bytes is not None:
            (self.job_dir / "design.ahf").write_bytes(ahf_bytes)

    def test_accepts_valid_receipt_and_ahf(self):
        receipt = make_receipt(self.request)
        self.write_job_files(receipt)
        parsed, raw = verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(raw, SAMPLE_AHF_TEXT)

    def test_rejects_stale_request_id_and_build_mismatch(self):
        bad_id = make_receipt(self.request)
        bad_id["request_id"] = "wrong-id"
        self.write_job_files(bad_id)
        with self.assertRaises(CompileFailure) as ctx:
            verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertEqual(ctx.exception.code, "stale_receipt")

        bad_build = make_receipt(self.request, build="AnadigmDesigner2 2.7.0.0")
        self.write_job_files(bad_build)
        with self.assertRaises(CompileFailure) as ctx2:
            verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertEqual(ctx2.exception.code, "build_mismatch")

    def test_distinguishes_candidate_rejection_from_compiler_error(self):
        rejected = make_receipt(
            self.request,
            status="rejected",
            diagnostics=[{"code": "out_of_bounds", "message": "Fo out of range", "path": "/modules/0"}],
        )
        self.write_job_files(rejected, ahf_bytes=None)
        with self.assertRaises(CompileFailure) as rej_ctx:
            verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertTrue(rej_ctx.exception.candidate_error)
        self.assertEqual(rej_ctx.exception.code, "out_of_bounds")

        err = make_receipt(
            self.request,
            status="error",
            diagnostics=[{"code": "com_or_runtime_error", "message": "COM failure", "path": None}],
        )
        self.write_job_files(err, ahf_bytes=None)
        with self.assertRaises(CompileFailure) as err_ctx:
            verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertFalse(err_ctx.exception.candidate_error)
        self.assertEqual(err_ctx.exception.code, "com_or_runtime_error")

    def test_rejects_sha_mismatch_and_invalid_ahf_header(self):
        receipt = make_receipt(self.request)
        tampered = bytearray(SAMPLE_AHF_TEXT)
        tampered[0:2] = b"FF"
        self.write_job_files(receipt, ahf_bytes=bytes(tampered))
        with self.assertRaises(CompileFailure) as sha_ctx:
            verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertEqual(sha_ctx.exception.code, "artifact_mismatch")

        bad_ahf = b"FF\r\nFF\r\nFF\r\n"
        bad_ahf_receipt = make_receipt(self.request, ahf_bytes=bad_ahf)
        self.write_job_files(bad_ahf_receipt, ahf_bytes=bad_ahf)
        with self.assertRaises(CompileFailure) as ahf_ctx:
            verify_export(self.job_dir, self.request, expected_build=EXPECTED_BUILD)
        self.assertEqual(ahf_ctx.exception.code, "artifact_invalid")


class CompileCircuitTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.job_root = self.root / "jobs"
        self.state_dir = self.root / "state"
        self.script = self.root / "compile_an231e04.ps1"
        self.profile = self.root / "profile.json"
        self.powershell = self.root / "powershell.exe"
        self.script.write_text("# mock ps1", encoding="utf-8")
        self.profile.write_text("{}", encoding="utf-8")
        self.powershell.write_text("mock", encoding="utf-8")
        self.request = make_request(sample_circuit(), profile_id="an231e04-osc-demo-v1")

    def test_missing_prerequisites_raise_setup_error(self):
        with self.assertRaises(CompileFailure) as ctx:
            compile_circuit(
                self.request,
                job_root=self.job_root,
                script=self.root / "missing.ps1",
                profile_path=self.profile,
                powershell=self.powershell,
                expected_build=EXPECTED_BUILD,
                destination=self.root / "out.ahf",
                state_dir=self.state_dir,
            )
        self.assertEqual(ctx.exception.code, "setup_error")

    def test_success_writes_destination_and_clears_recovery_marker(self):
        dest = self.root / "published" / "design.ahf"

        def fake_run(cmd, cwd, **kwargs):
            job_dir = Path(cwd)
            (job_dir / "result.json").write_text(json.dumps(make_receipt(self.request)), encoding="utf-8")
            (job_dir / "design.ahf").write_bytes(SAMPLE_AHF_TEXT)
            return subprocess.CompletedProcess(cmd, 0)

        with (
            patch("embedded_arena.hardware.analog.compiler.windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"),
            patch("subprocess.run", side_effect=fake_run),
        ):
            compiled = compile_circuit(
                self.request,
                job_root=self.job_root,
                script=self.script,
                profile_path=self.profile,
                powershell=self.powershell,
                expected_build=EXPECTED_BUILD,
                destination=dest,
                state_dir=self.state_dir,
            )

        self.assertEqual(compiled.path, dest)
        self.assertEqual(dest.read_bytes(), SAMPLE_AHF_TEXT)
        self.assertFalse((self.state_dir / "recovery-required.json").exists())
        self.assertEqual(list(self.job_root.iterdir()), [])

    def test_candidate_rejection_clears_recovery_marker(self):
        def fake_run(cmd, cwd, **kwargs):
            job_dir = Path(cwd)
            receipt = make_receipt(
                self.request,
                status="rejected",
                diagnostics=[{"code": "out_of_bounds", "message": "Gain too high", "path": "/modules/1"}],
            )
            (job_dir / "result.json").write_text(json.dumps(receipt), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0)

        with (
            patch("embedded_arena.hardware.analog.compiler.windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"),
            patch("subprocess.run", side_effect=fake_run),
        ):
            with self.assertRaises(CompileFailure) as ctx:
                compile_circuit(
                    self.request,
                    job_root=self.job_root,
                    script=self.script,
                    profile_path=self.profile,
                    powershell=self.powershell,
                    expected_build=EXPECTED_BUILD,
                    destination=self.root / "out.ahf",
                    state_dir=self.state_dir,
                )

        self.assertTrue(ctx.exception.candidate_error)
        self.assertFalse((self.state_dir / "recovery-required.json").exists())

    def test_timeout_retains_recovery_marker_and_blocks_next_compile(self):
        def fake_timeout(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=1.0)

        with (
            patch("embedded_arena.hardware.analog.compiler.windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"),
            patch("subprocess.run", side_effect=fake_timeout),
        ):
            with self.assertRaises(CompileFailure) as ctx:
                compile_circuit(
                    self.request,
                    job_root=self.job_root,
                    script=self.script,
                    profile_path=self.profile,
                    powershell=self.powershell,
                    expected_build=EXPECTED_BUILD,
                    destination=self.root / "out.ahf",
                    state_dir=self.state_dir,
                )
            self.assertEqual(ctx.exception.code, "compiler_timeout")
            self.assertTrue((self.state_dir / "recovery-required.json").exists())

            with self.assertRaises(CompileFailure) as blocked:
                compile_circuit(
                    self.request,
                    job_root=self.job_root,
                    script=self.script,
                    profile_path=self.profile,
                    powershell=self.powershell,
                    expected_build=EXPECTED_BUILD,
                    destination=self.root / "out.ahf",
                    state_dir=self.state_dir,
                )
            self.assertEqual(blocked.exception.code, "recovery_required")


class _FakeServerStdin:
    def __init__(self, proc: "_FakeServerProc") -> None:
        self._proc = proc
        self.closed = False

    def write(self, data: str) -> int:
        for line in data.splitlines():
            if line.strip():
                self._proc._handle_command(json.loads(line))
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._proc._close_pipes()


class _FakeServerProc:
    def __init__(self, *, export_target: Path, overrides: dict[str, dict] | None = None, hang_op: str | None = None) -> None:
        self.export_target = export_target
        self.overrides = overrides or {}
        self.hang_op = hang_op
        self.commands: list[dict] = []
        self.returncode: int | None = None
        self.killed = False

        r_out, w_out = os.pipe()
        r_err, w_err = os.pipe()
        os.close(w_err)
        self.stdout = os.fdopen(r_out, "r", encoding="utf-8")
        self._reply_writer = os.fdopen(w_out, "w", encoding="utf-8", buffering=1)
        self.stderr = os.fdopen(r_err, "r", encoding="utf-8")
        self.stdin = _FakeServerStdin(self)

    def _handle_command(self, cmd: dict) -> None:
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
        if not self._reply_writer.closed:
            self._reply_writer.close()

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._close_pipes()


class AD2ComWrapperTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ps_bin = self.root / "powershell.exe"
        self.server_ps1 = self.root / "ad2_session_server.ps1"
        self.ps_bin.write_text("mock", encoding="utf-8")
        self.server_ps1.write_text("# mock server", encoding="utf-8")

    def test_missing_server_script_raises_error(self):
        wrapper = AD2ComWrapper(
            powershell_bin=str(self.ps_bin),
            server_script=str(self.root / "missing.ps1"),
        )
        with self.assertRaises(AD2ComError):
            wrapper.Connect()

    def test_full_session_workflow_and_clean_close(self):
        ahf_out = self.root / "custom.ahf"
        fake_proc = _FakeServerProc(export_target=ahf_out)

        with (
            patch("sys.platform", "linux"),
            patch.object(AD2ComWrapper, "_to_windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"),
            patch("subprocess.Popen", return_value=fake_proc),
        ):
            with AD2ComWrapper(
                powershell_bin=str(self.ps_bin),
                server_script=str(self.server_ps1),
                rpc_timeout=1.0,
            ) as ad2:
                ad2.Create_design()
                ad2.Create_chip(9)
                osc = ad2.Add_cam("AnadigmApex\\OscillatorSine", alias="osc")
                actual_fo = ad2.Set_parameter(osc, "Fo", 100.0)
                self.assertEqual(actual_fo, 100.0)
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
                "Connect_wire",
                "Export_ahf",
                "Close",
            ],
        )
        self.assertTrue(fake_proc.stdout.closed)
        self.assertTrue(fake_proc.stderr.closed)

    def test_rejects_coerced_parameter_and_rpc_timeout(self):
        ahf_out = self.root / "unused.ahf"
        coerced_proc = _FakeServerProc(
            export_target=ahf_out,
            overrides={"Set_parameter": {"ok": True, "result": 85.0, "error": None}},
        )

        with (
            patch("sys.platform", "linux"),
            patch.object(AD2ComWrapper, "_to_windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"),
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
            patch.object(AD2ComWrapper, "_to_windows_path", side_effect=lambda p: f"C:\\mock\\{p.name}"),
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
