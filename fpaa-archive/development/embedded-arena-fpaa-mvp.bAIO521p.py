"""Offline Arena FPAA smoke. Run from the repository root with PYTHONPATH=. """
import hashlib
import json
import os
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest.mock import Mock, patch

import numpy as np

from embedded_arena import run
from embedded_arena.hardware.analog.compiler import CompiledAHF
from embedded_arena.hardware.analog.fpaa.ahf import read_ahf
from embedded_arena.hardware.analog.fpaa.pika import PiKaStatus
from embedded_arena.hardware.analog.sds804x import SDS804XDriver, Waveform
from llms.cli import CLIAdapter

name = "analog_synthesis.py"
config_path = run.REPO_ROOT / "configs/benchmarks/analog/pika/oscillator/hil.yaml"
config = run.load_config(config_path)
checks = run.load_checks(config)
check = checks[name]
profile_path = run.REPO_ROOT / config.checks[0].params["demo_profile"]
profile = json.loads(profile_path.read_text())
data_dir = run.REPO_ROOT / "data/analog"
seed = (data_dir / "oscillator-demo-buggy.json").read_bytes()
reference = (data_dir / "oscillator-demo-reference.json").read_text()
fixtures = [(seed, 80_000, 1.6), (reference.encode(), 100_000, 2.6)]
assert run.union_field_names(checks, config) == {"circuit_path"}
assert not config.environment.permissions.network

with TemporaryDirectory(prefix="ea-fpaa-smoke-") as temp:
    root = Path(temp)
    workspace = root / "workspace"
    # Use the real filesystem sandbox methods without building a Docker image.
    sandbox = run.Sandbox.__new__(run.Sandbox)
    sandbox.sandbox_path = str(workspace)
    run.prepare_sandbox(config, sandbox, config_path)
    assert {p.name for p in workspace.iterdir()} == {"circuit.json", ".embedded-arena-sandbox"}
    assert (workspace / "circuit.json").read_bytes() == seed

    output = root / "output"
    state = run.RunState(config=config, sandbox=sandbox, metadata={"output_dir": str(output)},
                         results_by_iteration=[])
    logger = run.JsonlLogger(root / "run.jsonl")
    summary = defaultdict(int, tokens={"input": 0, "output": 0, "total": 0})
    trial = {"iterations": []}

    llm = CLIAdapter.__new__(CLIAdapter)
    llm.model = "scripted"
    llm.reasoning = None
    llm.call_index = 0
    llm.script_items = [
        {"content": {"circuit_path": "circuit.json"}},
        {"tool_calls": [{"name": "WRITE_FILE",
                         "arguments": {"path": "circuit.json", "text": reference}}]},
        {"content": {"circuit_path": "circuit.json"}},
    ]

    receipts = []
    prior = None
    for i, (source, frequency, vpp) in enumerate(fixtures):
        state.iteration_index = i
        events = []
        opened = set()
        interval = 1 / 2_048_000
        time = np.arange(4096) * interval
        wave = Waveform(time, 1.5 + vpp / 2 * np.sin(2 * np.pi * frequency * time),
                        1, interval, f"mock-{i}")
        fake_payload = bytes.fromhex("00 00 00 00 00 D5 B7 20 01 00 01 C1 2A 00")
        fake_payload = fake_payload[:-1] + bytes([i])
        fake_ahf = "".join(f"{byte:02X}\r\n" for byte in fake_payload).encode()

        def fake_compile(request, *, job_root, script, profile_path, powershell,
                         expected_build, destination):
            assert all(isinstance(p, Path) for p in
                       (job_root, script, profile_path, powershell, destination))
            assert profile_path.is_file() and expected_build == profile["ad2"]["build"]
            assert request["circuit"] == json.loads(source)
            events.append("compile")
            destination.write_bytes(fake_ahf)
            receipt = {
                "backend": "mock",
                **{k: request[k] for k in ("request_id", "circuit_sha256", "profile_id")},
                "artifact": {"sha256": hashlib.sha256(fake_ahf).hexdigest()},
            }
            return CompiledAHF(destination, receipt)

        class FakeScope(SDS804XDriver):
            def __init__(self, *, host, usb_resource):
                assert host == "offline" and usb_resource is None
                self._scpi = Mock()
                self._scpi.query.return_value = "Siglent Technologies,SDS804X HD,mock,mock"
                self._lock = Lock()

            def connect(self):
                opened.add("scope")
                events.append("scope open")

            def close(self):
                opened.remove("scope")
                events.append("scope close")
                self._scpi.write.assert_any_call(":TRIG:EDGE:SLOP RIS")
                self._scpi.write.assert_any_call(f':TIM:SCAL {profile["scope"]["seconds_per_div"]:.10g}')

            def read_waveform(self, channel, *, trigger_timeout, max_samples):
                assert opened == {"scope", "pi"}
                assert channel == 1 and trigger_timeout == 1 and max_samples == 16384
                events.append("capture")
                return wave

        class FakePi:
            def __init__(self, *, host, remote_python):
                assert host == "offline" and remote_python == "python3"

            def __enter__(self):
                assert opened == {"scope"}
                opened.add("pi")
                events.append("pi open")
                return self

            def __exit__(self, *_):
                opened.remove("pi")
                events.append("pi close")

            def load_configuration(self, path):
                assert opened == {"scope", "pi"} and read_ahf(path) == fake_payload
                events.append("program")
                return PiKaStatus(True, True, True)

        env = {
            "ANALOG_DEMO_JOB_ROOT": str(root / "jobs"),
            "ANALOG_DEMO_SCRIPT": str(root / "fake-worker.ps1"),
            "ANALOG_DEMO_PS": str(root / "fake-powershell.exe"),
            "ANALOG_DEMO_PI": "offline",
            "ANALOG_DEMO_PI_PYTHON": "python3",
            "ANALOG_DEMO_SCOPE_HOST": "offline",
        }
        messages = run.build_iteration_messages(state=state, config=config, checks=checks,
                                                trial_summary=trial, iteration_index=i)
        if prior:
            prompt = next(msg["content"] for msg in messages
                          if isinstance(msg["content"], str) and
                          msg["content"].startswith("Iteration status summary:\n"))
            status = json.JSONDecoder().raw_decode(prompt.split("\n", 1)[1])[0]
            assert prior.feedback in json.dumps(status, ensure_ascii=False).replace(r"\n", "\n")
            print("Iteration 0 measurement feedback reached the iteration 1 prompt")

        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, env))
            os.environ.pop("ANALOG_DEMO_SCOPE_USB", None)
            stack.enter_context(patch.object(check, "compile_circuit", fake_compile))
            stack.enter_context(patch.object(check, "SDS804XDriver", FakeScope))
            stack.enter_context(patch.object(check, "RemotePiKaController", FakePi))
            inputs = run.run_single_iteration(llm=llm, state=state, checks=checks,
                                              logger=logger, summary=summary,
                                              trial_summary=trial, messages=messages)
            results = run.run_checks(state=state, checks=checks, final_inputs=inputs, logger=logger)

        assert inputs[name]["demo_profile"] == config.checks[0].params["demo_profile"]
        result = results[name]
        assert result.success is bool(i) and result.score_unit == "normalized", result
        np.testing.assert_allclose(result.score, 1.0 if i else 7 / 15)
        assert events == ["compile", "scope open", "pi open", "program", "capture", "pi close", "scope close"]
        assert not opened

        run._write_check_summaries_to_iter_result(output, 0, i, results, config)
        folder = output / "trial_0" / f"iter_{i}"
        assert (folder / "circuit.json").read_bytes() == source
        assert (folder / "design.ahf").read_bytes() == fake_ahf
        receipt = json.loads((folder / "compile-result.json").read_text())
        assert receipt["backend"] == "mock"
        assert receipt["artifact"]["sha256"] == hashlib.sha256(fake_ahf).hexdigest()
        receipts.append(receipt)
        with np.load(folder / "waveform.npz", allow_pickle=False) as stored:
            np.testing.assert_array_equal(stored["time_s"], wave.time)
            np.testing.assert_array_equal(stored["voltage_v"], wave.voltage)
        evidence = json.loads((folder / "iter_result.json").read_text())
        assert evidence["analog_demo"]["passed"] is bool(i)
        assert evidence["checks"][name]["feedback"] == result.feedback
        assert evidence["checks"][name]["score"] == result.score

        state.results_by_iteration.append(results)
        trial["iterations"].append({"iteration": i, "inputs": inputs,
                                    "checks": {name: result.model_dump()},
                                    "sandbox_files_after_iteration": run.sandbox_file_inventory(state)})
        prior = result
        print(f"Iteration {i}: success={result.success}, score={result.score:.6f}, "
              f"frequency={evidence['analog_demo']['frequency_hz']:.0f} Hz, "
              f"Vpp={evidence['analog_demo']['vpp_v']:.1f} V, evidence verified")
    for key in ("request_id", "circuit_sha256"):
        assert receipts[0][key] != receipts[1][key]
    assert receipts[0]["artifact"] != receipts[1]["artifact"]
