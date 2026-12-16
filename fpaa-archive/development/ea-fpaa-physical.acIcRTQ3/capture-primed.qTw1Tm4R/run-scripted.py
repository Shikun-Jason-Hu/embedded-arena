"""Instrument the real pipeline for the physical scripted test."""
from dataclasses import asdict
from functools import wraps
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter, sleep
from dotenv import load_dotenv
from embedded_arena import run
from embedded_arena.hardware.analog.compiler import _default_state_dir
from embedded_arena.hardware.analog.sds804x import SDS804XDriver

root = Path(__file__).parent
load_dotenv(run.REPO_ROOT / ".env")
os.environ.pop("ANALOG_DEMO_SCOPE_HOST", None)
args = run.parse_args()
if args.llm != "cli/scripted":
    raise SystemExit("Only the local scripted provider is allowed.")
if not Path(os.environ["CLI_LLM_SCRIPT"]).is_file():
    raise SystemExit("Missing scripted responses.")
marker = _default_state_dir() / "recovery-required.json"
if marker.exists():
    raise SystemExit(f"Compiler has a pending recovery marker: {marker}")
with SDS804XDriver(usb_resource=os.environ["ANALOG_DEMO_SCOPE_USB"]) as scope:
    print("Scope:", scope.identify(), flush=True)

def trace(stage, **fields):
    with (root / "hardware-timing.jsonl").open("a") as log:
        log.write(json.dumps(dict(stage=stage, **fields)) + "\n")

def ad2():
    reply = subprocess.check_output(
        [os.environ["ANALOG_DEMO_PS"], "-NoProfile", "-NonInteractive", "-Command",
         '@(Get-Process -Name AD0,AD20 -ErrorAction SilentlyContinue) | ForEach-Object { "{0} {1} {2}" -f $_.Id,$_.StartTime.ToUniversalTime().Ticks,[bool]$_.MainWindowTitle }'],
        text=True, timeout=10)
    return sorted(reply.splitlines())

load_checks = run.load_checks

def instrumented_checks(config):
    checks = load_checks(config)
    module = checks["analog_synthesis.py"]
    compile_real = module.compile_circuit
    capture_real = module.program_and_capture
    scope_type = module.SDS804XDriver
    pi_type = module.RemotePiKaController
    stopped = False

    @wraps(compile_real)
    def timed_compile(request, **kwargs):
        nonlocal stopped
        if stopped:
            raise RuntimeError("Stopped after previous hardware or compiler failure.")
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
        return compiled

    class TimedScope(scope_type):
        def configure_channel(self, channel, **kwargs):
            kwargs["volts_per_div"] = 0.1
            return super().configure_channel(channel, **kwargs)

        def configure_edge_trigger(self, channel, *, level, slope="rising"):
            trace("scope_trigger_override", channel=channel, level=0.08, slope=slope)
            return super().configure_edge_trigger(channel, level=0.08, slope=slope)

        def set_timebase(self, seconds_per_div):
            trace("scope_timebase_override", seconds_per_div=0.001)
            return super().set_timebase(0.001)

        def read_waveform(self, channel, *, trigger_timeout, max_samples):
            when = perf_counter()
            try:
                self._scpi.write(":TRIG:MODE AUTO")
                sleep(1)
                wave = super().read_waveform(channel, trigger_timeout=5, max_samples=max_samples)
            except Exception as exc:
                trace("capture_error", seconds=perf_counter() - when,
                      error=type(exc).__name__, message=str(exc))
                raise
            trace("capture", seconds=perf_counter() - when, acquisition_id=wave.acquisition_id,
                  sample_count=wave.sample_count, sample_interval=wave.sample_interval)
            return wave

    class ObservedPi(pi_type):
        def connect(self):
            super().connect()
            trace("pi_connected")

        def load_configuration(self, path):
            status = super().load_configuration(path)
            trace("pi_program", status=asdict(status), ahf=str(path))
            return status

        def close(self):
            super().close()
            trace("pi_closed")

    @wraps(capture_real)
    def guarded_capture(*args, **kwargs):
        nonlocal stopped
        try:
            return capture_real(*args, **kwargs)
        except Exception as exc:
            stopped = True
            trace("program_or_capture_error", error=type(exc).__name__, message=str(exc))
            raise

    module.SDS804XDriver = TimedScope
    module.RemotePiKaController = ObservedPi
    module.compile_circuit = timed_compile
    module.program_and_capture = guarded_capture
    return checks

run.load_checks = instrumented_checks
run.run_experiment(args)
