"""Run the physical FPAA demo with the existing OpenAI provider."""
from dataclasses import asdict
from contextlib import ExitStack, nullcontext
from functools import wraps
import json
import struct
import numpy as np
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter, sleep
from dotenv import load_dotenv
from embedded_arena import run
from embedded_arena.hardware.analog.compiler import _default_state_dir
from embedded_arena.hardware.analog.sds804x import SDS804XDriver

load_dotenv(run.REPO_ROOT / ".env")
# An explicit physical run uses USBTMC, even if an old LAN override is present.
os.environ.pop("ANALOG_DEMO_SCOPE_HOST", None)
for key, expected_type in (
    ("ANALOG_DEMO_JOB_ROOT", "directory"),
    ("ANALOG_DEMO_PS", "file"),
    ("ANALOG_DEMO_SCRIPT", "file"),
):
    value = os.environ.get(key)
    if not value or not getattr(Path(value), {"directory": "is_dir", "file": "is_file"}[expected_type])():
        raise SystemExit(f"{key} must point to an existing {expected_type}.")
if not os.environ.get("OPENAI_API_KEY", "").strip():
    raise SystemExit("OPENAI_API_KEY is missing.")
if (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/") != "https://api.openai.com/v1":
    raise SystemExit("Expected the official OpenAI API endpoint.")
if os.environ.get("OPENAI_USE_CHAT_COMPLETIONS") == "1":
    raise SystemExit("This demo expects the OpenAI Responses API. Unset OPENAI_USE_CHAT_COMPLETIONS.")
if not os.environ.get("ANALOG_DEMO_SCOPE_USB"):
    raise SystemExit("ANALOG_DEMO_SCOPE_USB is missing.")
marker = _default_state_dir() / "recovery-required.json"
if marker.exists():
    raise SystemExit(f"Compiler recovery is pending: {marker}")

config_path = run.REPO_ROOT / "configs/benchmarks/analog/pika/oscillator/hil.yaml"
model_config = run.load_config(config_path)
assert not model_config.environment.permissions.network
assert {f.dst: f.src for f in model_config.environment.files} == {
    "circuit.json": "data/analog/oscillator-demo-buggy.json",
}
profile_path = run.REPO_ROOT / model_config.checks[0].params["demo_profile"]
objective = json.loads(profile_path.read_text())["objective"]
assert (objective["target_frequency_hz"], objective["frequency_tolerance_hz"],
        objective["target_vpp_v"], objective["vpp_tolerance_v"]) == (100000, 1500, 2.6, 0.2)

settings = json.loads(profile_path.read_text())["scope"]

def prepare_channel(scope):
    scope._scpi.write(":CHAN1:PROB VAL,1.00E+00")
    scope._scpi.write(":CHAN1:IMP ONEMeg")

def verify_scope(scope):
    expected = {"CHAN1:PROB": 1., "CHAN1:SCAL": .5, "CHAN1:OFFS": -1.5,
                "TRIG:EDGE:LEV": 1.5, "TIM:SCAL": .0001, "CHAN1:COUP": "DC",
                "CHAN1:IMP": "ONEM", "TRIG:EDGE:SLOP": "RIS", "TRIG:EDGE:SOUR": "C1",
                "TRIG:TYPE": "EDGE"}
    actual = {k: scope._scpi.query(":" + k + "?").strip() for k in expected}
    for k, v in expected.items():
        if not (actual[k].upper().startswith(v) if isinstance(v, str) else float(actual[k]) == v):
            raise RuntimeError(f"Scope readback mismatch {k} {actual[k]} expected {v}")
    return actual

check_only = sys.argv[1:2] == ["--check-config"]
if check_only:
    del sys.argv[1]
args = run.parse_args()
if ((args.llm, args.reasoning, args.trials, args.iterations) != ("openai/gpt-5.4", "low", 1, 5)
        or not args.stop_on_pass or not args.snapshot_sandbox
        or Path(args.config).resolve() != config_path.resolve() or args.config_overrides):
    raise SystemExit("Unexpected model, benchmark, or trial settings.")
print("GPT-5.4  |  Low reasoning  |  1 trial  |  Up to 5 iterations  |  Stop on pass", flush=True)

with SDS804XDriver(usb_resource=os.environ["ANALOG_DEMO_SCOPE_USB"]) as scope:
    identity = scope.identify()
    if "SDS804X" not in identity:
        raise SystemExit(f"Unexpected scope identity: {identity}")
    print("Scope:", identity, flush=True)
    prepare_channel(scope)
    scope.configure_channel(1, enabled=True, coupling=settings["coupling"],
                            volts_per_div=settings["volts_per_div"], offset=settings["offset_v"])
    scope.configure_edge_trigger(1, level=settings["trigger_level_v"], slope=settings["trigger_slope"])
    scope.set_timebase(settings["seconds_per_div"])
    print(verify_scope(scope), flush=True)

if check_only:
    print("OpenAI credential present; compiler paths and profile validated; recovery marker absent.")
    print("Scope identity checked over USBTMC and session closed.")
    raise SystemExit(0)

root = Path(args.output_dir).resolve()
root.mkdir(parents=True, exist_ok=True)

def trace(stage, **fields):
    with (root.parent / "hardware-timing.jsonl").open("a") as log:
        log.write(json.dumps(dict(stage=stage, **fields)) + "\n")

def ad2():
    reply = subprocess.check_output(
        [os.environ["ANALOG_DEMO_PS"], "-NoProfile", "-NonInteractive", "-Command",
         '@(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue) | ForEach-Object { "{0} {1} {2}" -f $_.Id,$_.StartTime.ToUniversalTime().Ticks,[bool]$_.MainWindowTitle }'],
        text=True, timeout=10)
    return sorted(reply.splitlines())

load_checks = run.load_checks

def display_iteration(index, limit, directory, values, result):
    if not (directory / "scope.json").exists():
        print(f"Iteration {index + 1}/{limit}  |  FAIL  |  No physical capture", flush=True)
        return
    measurement = json.loads((directory / "iter_result.json").read_text())["analog_demo"]
    scope_data = json.loads((directory / "scope.json").read_text())
    print(
        f"\nIteration {index + 1}/{limit}  |  {'PASS' if result.success else 'FAIL'}  |  Score {result.score:.4f}\n"
        f"  Candidate     {values['osc']['frequency_setting']:g} kHz    Gain {values['amp']['gain_setting']:g} V/V\n"
        f"  Waveform      {measurement['frequency_hz']/1000:.3f} kHz    {measurement['vpp_v']:.4f} Vpp\n"
        f"  Scope CH1     {scope_data['native_frequency_hz']/1000:.3f} kHz    {scope_data['native_vpp']:.4f} Vpp",
        flush=True,
    )

class Presentation:
    """Own the capture contexts until the check fails or the presenter exits."""
    def __init__(self):
        self.sessions = ExitStack()
        self.active = False

    def open_scope(self, driver, **kwargs):
        self.scope = self.sessions.enter_context(driver(**kwargs))
        return nullcontext(self.scope)

    def open_pi(self, controller, **kwargs):
        self.pi = self.sessions.enter_context(controller(**kwargs))
        return nullcontext(self.pi)

    def finish_iteration(self, passed):
        if not passed:
            self.sessions.close()
            return
        self.scope._scpi.write(":TRIG:MODE AUTO")
        sleep(0.5)
        if self.scope._scpi.query(":TRIG:STAT?").upper() == "STOP":
            raise RuntimeError("Scope did not resume continuous acquisition")
        self.active = True
        trace("continuous_acquisition")

    def hold(self):
        if not self.active:
            return
        print("PASS — Physical waveform active.", flush=True)
        print("Press Ctrl+C to release the FPAA and close the demonstration.", flush=True)
        try:
            while True:
                sleep(2)
                status = self.pi.get_status()
                if not (status.cfgflg_b and status.activate and status.err_b):
                    raise RuntimeError(f"PiKa lost activation during presentation: {status}")
        except KeyboardInterrupt:
            print("\nReleasing the FPAA.", flush=True)

presentation = Presentation()

def stopped_measurements(scope):
    scpi = scope._scpi
    def require_stop():
        if scpi.query(":TRIG:STAT?").upper() != "STOP":
            raise RuntimeError("Acquisition resumed during native measurements")
    require_stop()
    scpi.write(":MEAS:SIMP:SOUR C1")
    for item in ("FREQ", "PKPK"):
        scpi.write(f":MEAS:SIMP:ITEM {item},ON")
    # Enable each item once. Poll pending results without rearming or reconfiguring.
    for attempt in range(1, 17):
        require_stop()
        values = [scpi.query(f":MEAS:SIMP:VAL? {item}").strip() for item in ("FREQ", "PKPK")]
        require_stop()
        if "****" not in values:
            frequency, vpp = map(float, values)
            if not (np.isfinite(frequency) and frequency > 0 and np.isfinite(vpp) and vpp > 0):
                raise RuntimeError(f"Invalid CH1 measurements {values}")
            return frequency, vpp, attempt
        if attempt < 16:
            sleep(0.2)
    raise RuntimeError(f"CH1 measurements unavailable on stopped record {values}")

def instrumented_checks(config):
    checks = load_checks(config)
    module = checks["analog_synthesis.py"]
    compile_real = module.compile_circuit
    capture_real = module.program_and_capture
    scope_type = module.SDS804XDriver
    pi_type = module.RemotePiKaController
    directory = None
    stopped = False
    acquisition_id = None

    @wraps(compile_real)
    def timed_compile(request, **kwargs):
        nonlocal stopped
        if stopped:
            raise RuntimeError("Stopped after previous hardware or compiler failure.")
        (directory / "circuit.json").write_text(json.dumps(request["circuit"], indent=2))
        if directory.name == "iter_0" and request["circuit"] != json.loads((run.REPO_ROOT / "data/analog/oscillator-demo-buggy.json").read_text()):
            raise RuntimeError("Original circuit required")
        before = ad2()
        if len(before) == 1 or any(row.endswith(" True") for row in before):
            stopped = True
            raise RuntimeError("An AD2 process may be in use; refusing to start compiler.")
        when = perf_counter()
        try:
            compiled = compile_real(request, **kwargs)
        except Exception as exc:
            stopped = True
            trace("compile_error", error=type(exc).__name__, message=str(exc))
            raise
        finally:
            elapsed = perf_counter() - when
            after = ad2()
            trace("compile", seconds=elapsed, request_id=request["request_id"],
                  ad2_before=before, ad2_after=after)
        if before != after:
            stopped = True
            raise RuntimeError("AD2 process identities changed. Verify cleanup before retrying.")
        (directory / "compile-result.json").write_text(json.dumps(compiled.receipt, indent=2))
        return compiled

    class TimedScope(scope_type):
        def configure_channel(self, channel, **kwargs):
            prepare_channel(self)
            return super().configure_channel(channel, **kwargs)

        def set_timebase(self, seconds_per_div):
            super().set_timebase(seconds_per_div)
            trace("scope_verified", identity=identity, settings=verify_scope(self))

        def read_waveform(self, channel, *, trigger_timeout, max_samples):
            nonlocal acquisition_id
            when = perf_counter()
            try:
                self._scpi.write(":TRIG:MODE AUTO")
                sleep(5)
                wave = super().read_waveform(channel, trigger_timeout=5, max_samples=max_samples)
            except Exception as exc:
                trace("capture_error", seconds=perf_counter() - when,
                      error=type(exc).__name__, message=str(exc))
                raise
            acquisition_id = wave.acquisition_id
            trace("capture", seconds=perf_counter() - when, acquisition_id=wave.acquisition_id,
                  sample_count=wave.sample_count, sample_interval=wave.sample_interval)
            np.savez_compressed(directory / "waveform.npz", time_s=wave.time, voltage_v=wave.voltage)
            desc = self._scpi.query_block(":WAV:PRE?", 4096)
            (directory / "wavedesc.bin").write_bytes(desc)
            probe = struct.unpack_from("<f", desc, 328)[0]
            native_hz, native, attempts = stopped_measurements(self)
            v = wave.voltage
            data = dict(native_frequency_hz=native_hz, native_attempts=attempts,
                        derived_frequency_hz=float(module.calculate_frequency(wave.time, v)),
                        native_vpp=native, derived_vpp=float(np.ptp(v)), probe=probe,
                        minimum=float(v.min()), maximum=float(v.max()), mean=float(v.mean()),
                        outside_headroom=float(np.mean((v < settings["safe_min_v"]) |
                                                        (v > settings["safe_max_v"]))),
                        sample_interval=wave.sample_interval, count=wave.sample_count,
                        acquisition_id=acquisition_id, settings=verify_scope(self))
            (directory / "scope.json").write_text(json.dumps(data, indent=2))
            trace("scope_metrics", **data)
            if self._scpi.query(":TRIG:STAT?").upper() != "STOP" or probe != 1 or not np.isfinite(native):
                raise RuntimeError("Invalid stopped acquisition or attenuation")
            if not np.isfinite(v).all() or wave.sample_interval > 2e-7 or np.ptp(v) < settings["min_signal_vpp_v"]:
                raise RuntimeError("Invalid waveform or no signal")
            if abs(native - np.ptp(v)) > 0.05:
                raise RuntimeError("Native and waveform Vpp disagree by over 50 mV")
            # Distinguish clipping inside the supply rails from sustained overvoltage.
            if np.median(v) < 0 or np.median(v) > 3.3 or np.percentile(v, .1) < -.3 or np.percentile(v, 99.9) > 3.6:
                raise RuntimeError("Abnormal output voltage")
            return wave

    class ObservedPi(pi_type):
        def connect(self):
            super().connect()
            trace("pi_connected")

        def load_configuration(self, path):
            status = super().load_configuration(path)
            trace("pi_program", status=asdict(status), ahf=str(path))
            if not (status.cfgflg_b and status.activate and status.err_b):
                raise RuntimeError(f"PiKa status {status}")
            return status

        def close(self):
            super().close()
            trace("pi_closed")

    @wraps(capture_real)
    def guarded_capture(ahf, **kwargs):
        nonlocal stopped, directory
        directory = Path(ahf).parent
        try:
            return capture_real(ahf, **kwargs)
        except Exception as exc:
            stopped = True
            trace("program_or_capture_error", error=type(exc).__name__, message=str(exc))
            raise

    original_check = module.check
    original_save = module.save_evidence

    @wraps(original_save)
    def save_with_provenance(iter_dir, *, record, source=None, waveform=None, receipt=None):
        return original_save(
            iter_dir, record={**record, "evidence": "physical",
                              "acquisition_id": acquisition_id},
            source=source, waveform=waveform, receipt=receipt,
        )

    @wraps(original_check)
    def check_with_feedback(state, input):
        nonlocal directory
        directory = (Path(state.metadata["output_dir"]) / f"trial_{state.trial_index}"
                     / f"iter_{state.iteration_index}")
        try:
            result = original_check(state, input)
            presentation.finish_iteration(result.success)
        except Exception as exc:
            raise run.ExperimentSetupError(str(exc)) from exc
        circuit = json.loads((directory / "circuit.json").read_text())
        values = {module["id"]: module["params"] for module in circuit["modules"]}
        display_iteration(state.iteration_index, args.iterations, directory, values, result)
        settings = (
            f"Measured candidate: Fo={values['osc']['frequency_setting']} kHz, "
            f"G={values['amp']['gain_setting']} V/V."
        )
        bands = "Pass bands: 98.5–101.5 kHz and 2.4–2.8 Vpp."
        return result.model_copy(update={"feedback": f"{settings}\n{bands}\n{result.feedback}"})

    module.save_evidence = save_with_provenance
    module.check = check_with_feedback
    module.SDS804XDriver = lambda **kw: presentation.open_scope(TimedScope, **kw)
    module.RemotePiKaController = lambda **kw: presentation.open_pi(ObservedPi, **kw)
    module.compile_circuit = timed_compile
    module.program_and_capture = guarded_capture
    return checks

if __name__ == "__main__":
    run.load_checks = instrumented_checks
    with presentation.sessions:
        run.run_experiment(args)
        presentation.hold()
