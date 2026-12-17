# File: test_fpaa_native.py
# Purpose: Exercise native Arena trials with simulated scope, compiler and Pi sessions.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Offline integration of the real CLI, runner, FPAA check, and scope commands."""

import json
import shutil
import struct
import sys
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from embedded_arena import cli, run
from embedded_arena.hardware.analog import acquisition, compiler
from embedded_arena.hardware.analog.fpaa.pika import PiKaStatus
from embedded_arena.hardware.analog.sds804x import SCPIError, SDS804XDriver, Waveform

CONFIG = run.REPO_ROOT / "configs/benchmarks/analog/pika/oscillator/hil.yaml"


def test_stopped_retries_do_not_rearm():
    """Keep scalar retries on the same stopped record."""
    scope = SDS804XDriver("unused")
    scope._scpi = io = MagicMock()
    io.query.side_effect = ["STOP", "STOP", "****", "2.5", "STOP", "STOP", "100100", "2.6", "STOP"]
    data = scope.stopped_measurements(1, attempts=2, retry_s=0)
    assert data == {"native_frequency_hz": 100100, "native_vpp": 2.6, "native_attempts": 2}
    assert [call.args[0] for call in io.write.call_args_list] == [
        ":MEAS:SIMP:SOUR C1",
        ":MEAS:SIMP:ITEM FREQ,ON",
        ":MEAS:SIMP:ITEM PKPK,ON",
    ]
    for status, error in [("STOP", "unavailable"), ("AUTO", "resumed")]:
        io.query.side_effect = ["STOP", "STOP", "****", "2.5", status]
        with pytest.raises(SCPIError, match=error):
            scope.stopped_measurements(1, attempts=1, retry_s=0)


def test_scope_readback():
    """Check the profile against simulated instrument settings."""
    scope = SDS804XDriver("unused")
    scope._scpi = io = MagicMock()
    settings = json.loads((run.REPO_ROOT / "data/analog/oscillator-demo-profile.json").read_text())[
        "scope"
    ]
    scope.configure_channel(1, probe_attenuation=1, impedance_ohm=1000000, volts_per_div=0.5)
    assert [call.args[0] for call in io.write.call_args_list] == [
        ":CHAN1:PROB VAL,1.000000E+00",
        ":CHAN1:IMP ONEMeg",
        ":CHAN1:SCAL 0.5",
    ]
    replies = ["1", "ONEMeg", "DC", ".5", "-1.5", ".0001", "EDGE", "C1", "1.5", "RISing"]
    io.query.side_effect = replies
    scope.verify_settings(settings)
    io.query.side_effect = ["10", *replies[1:]]
    with pytest.raises(SCPIError, match="PROB"):
        scope.verify_settings(settings)


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """Return CLI arguments and simulated scope and Pi handles. Use monkeypatch to isolate
    model, compiler and hardware calls under tmp_path.
    """
    monkeypatch.setattr(sys, "argv", ["embedded-arena"])
    monkeypatch.setattr(run, "load_dotenv", lambda: None)
    monkeypatch.setenv("ANALOG_DEMO_PI", "invalid")
    for key in ("PS", "JOB_ROOT", "SCRIPT"):
        monkeypatch.setenv("ANALOG_DEMO_" + key, str(tmp_path))
    monkeypatch.setattr(compiler, "check_environment", lambda: None)
    monkeypatch.setattr(compiler, "ad2_processes", list)
    monkeypatch.setattr(run, "build_llm", MagicMock(return_value=None))
    monkeypatch.setattr(acquisition, "time", MagicMock(perf_counter=lambda: 1))
    scope = MagicMock()
    scope.__enter__.return_value = scope
    scope.identify.return_value = "Siglent,SDS804X HD"
    scope.verify_settings.return_value = {"CH1": "1x"}
    scope.is_stopped.side_effect = [True, True, False]
    pi = MagicMock()
    pi.__enter__.return_value = pi
    pi.load_configuration.return_value = pi.get_status.return_value = PiKaStatus(True, True, True)
    monkeypatch.setattr(acquisition, "SDS804XDriver", lambda **kw: scope)
    monkeypatch.setattr(acquisition, "RemotePiKaController", lambda **kw: pi)
    descriptor = bytearray(346)
    struct.pack_into("<f", descriptor, 328, 1.0)
    t = np.arange(10000) * 1e-7
    scope.read_waveform.side_effect = [
        Waveform(t, 1.5 + 1.3 * np.sin(2 * np.pi * f * t), 1, 1e-7, str(f), bytes(descriptor))
        for f in (80000, 100000)
    ]
    scope.stopped_measurements.side_effect = [
        {"native_frequency_hz": f, "native_vpp": 2.6, "native_attempts": 1} for f in (80100, 100100)
    ]

    # Replace only the Windows boundary so real trial evidence still uses request IDs.
    def compile_offline(request, *, destination, **kwargs):
        """Write a stand-in artifact to destination and return the matching request identity."""
        destination.write_bytes(b"offline")
        return compiler.CompiledAHF(destination, {"request_id": request["request_id"]})

    monkeypatch.setattr(compiler, "compile_circuit", compile_offline)

    def init(self, sandbox_path, **kwargs):
        """Point the simulated sandbox at sandbox_path without launching a container."""
        self.sandbox_path = sandbox_path
        Path(sandbox_path).mkdir()

    monkeypatch.setattr(run.Sandbox, "__init__", init)
    monkeypatch.setattr(run.Sandbox, "clean", lambda self: None)
    monkeypatch.setattr(
        run.Sandbox,
        "copy_to_playground",
        lambda self, src, dst: shutil.copy(src, Path(self.sandbox_path) / dst),
    )

    # Use a deterministic second proposal to exercise early stopping and presentation.
    def submit(*, state, checks, **kwargs):
        """Prepare the iteration's circuit in state and return the normalized check inputs."""
        if state.iteration_index:
            path = Path(state.sandbox.sandbox_path) / "circuit.json"
            candidate = json.loads(path.read_text())
            candidate["modules"][0]["params"]["frequency_setting"] = 100
            path.write_text(json.dumps(candidate))
        return run.normalize_final_inputs(checks, {"circuit_path": "circuit.json"}, state.config)

    monkeypatch.setattr(run, "run_single_iteration", submit)
    args = [
        "run",
        str(CONFIG),
        "--llm",
        "openai/gpt-5.4",
        "--reasoning",
        "low",
        "--iterations",
        "5",
        "--trials",
        "1",
        "--stop-on-pass",
        "--snapshot-sandbox",
        "--output-dir",
        str(tmp_path / "out"),
        "--sandbox-path",
        str(tmp_path / "sandbox"),
    ]
    return args, scope, pi


def test_config_only(bench, tmp_path):
    """Complete preflight without running a trial."""
    args, scope, pi = bench
    cli.main([*args, "--check-config", "--hold-on-pass"])
    run.build_llm.assert_not_called()
    assert not (tmp_path / "out").exists()
    pi.load_configuration.assert_not_called()
    scope.read_waveform.assert_not_called()


@pytest.mark.parametrize("hold", [False, True])
def test_cli_run(bench, tmp_path, hold, capsys):
    """Check CLI evidence and resource lifetime with and without presentation."""
    args, scope, pi = bench
    out = tmp_path / "out"
    if hold:
        args.append("--hold-on-pass")

        # Exercise the same exit path as a terminal interrupt without waiting for input.
        def interrupt():
            """Report active pins once, then interrupt after verifying summary publication."""
            if pi.get_status.call_count == 1:
                return PiKaStatus(True, True, True)
            assert (out / "summary.json").is_file()
            assert "ended_at" in json.loads((out / "summary.json").read_text())
            assert pi.__exit__.call_count == 1
            raise KeyboardInterrupt

        pi.get_status.side_effect = interrupt
    cli.main(args)
    iters = json.loads((out / "summary.json").read_text())["trials"][0]["iterations"]
    assert len(iters) == 2
    assert pi.__exit__.call_count == 2
    assert scope.run_continuous.call_count == 2 + hold
    assert sum(call.args == (5,) for call in acquisition.time.sleep.call_args_list) == 2
    assert ("Press Ctrl+C" in capsys.readouterr().out) == hold
    d = out / "trial_0/iter_1"
    for name in [
        "circuit.json",
        "design.ahf",
        "compile-result.json",
        "waveform.npz",
        "wavedesc.bin",
        "hardware-timing.jsonl",
        "sandbox_snapshot/circuit.json",
    ]:
        assert (d / name).exists()
    record = json.loads((d / "iter_result.json").read_text())
    assert record["analog_demo"]["passed"]
    assert record["analog_demo"]["frequency_hz"] == pytest.approx(100000)
    assert json.loads((d / "scope.json").read_text())["native_frequency_hz"] == 100100
    assert "Pass bands" in record["checks"]["analog_synthesis.py"]["feedback"]


def test_capture_failure_aborts_and_releases(bench):
    """Release both sessions when waveform capture aborts."""
    args, scope, pi = bench
    scope.stopped_measurements.side_effect = SCPIError("unavailable")
    with pytest.raises(run.ExperimentSetupError, match="unavailable"):
        cli.main([*args, "--hold-on-pass"])
    pi.__exit__.assert_called_once()
    assert scope.__exit__.call_count == 2


def test_no_hold_on_summary_failure(bench, monkeypatch):
    """Skip presentation if the passing summary cannot be saved."""
    args, scope, pi = bench
    original = run._save_trial_checkpoint

    def save(output, trial, summary):
        """Inject checkpoint failure during the simulated trial to exercise presentation
        cleanup.
        """
        if len(summary["iterations"]) == 2:
            raise OSError("checkpoint failure")
        original(output, trial, summary)

    monkeypatch.setattr(run, "_save_trial_checkpoint", save)
    with pytest.raises(OSError, match="checkpoint failure"):
        cli.main([*args, "--hold-on-pass"])
    pi.get_status.assert_not_called()
    assert pi.__exit__.call_count == 2
    assert scope.__exit__.call_count == 3


def test_unchanged_first_submission_required(bench, monkeypatch):
    """Prevent a tuned circuit from replacing the required baseline."""
    args, scope, pi = bench
    original = run.run_single_iteration

    def premature_change(**kwargs):
        """Change the baseline before forwarding the iteration to the submission fixture."""
        path = Path(kwargs["state"].sandbox.sandbox_path) / "circuit.json"
        candidate = json.loads(path.read_text())
        candidate["modules"][0]["params"]["frequency_setting"] = 100
        path.write_text(json.dumps(candidate))
        return original(**kwargs)

    monkeypatch.setattr(run, "run_single_iteration", premature_change)
    with pytest.raises(run.ExperimentSetupError, match="original circuit"):
        cli.main(args)
    pi.load_configuration.assert_not_called()
    scope.read_waveform.assert_not_called()


def test_hold_requires_early_stop(bench):
    """Reject presentation when later iterations could reuse the board."""
    args, scope, _ = bench
    args.remove("--stop-on-pass")
    with pytest.raises(ValueError, match="stop-on-pass"):
        cli.main([*args, "--hold-on-pass"])
    scope.identify.assert_not_called()
    run.build_llm.assert_not_called()
