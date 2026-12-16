"""Run the FPAA hybrid check with real AD2 and scope, and no Pi connection."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values, load_dotenv
from embedded_arena import run
from embedded_arena.hardware.analog.compiler import _default_state_dir
from embedded_arena.hardware.analog.fpaa.ahf import read_ahf
from embedded_arena.hardware.analog.fpaa.pika import PiKaStatus
from embedded_arena.hardware.analog.sds804x import SDS804XDriver

SCOPE_SETTINGS = {
    "channel": 1,
    "coupling": "DC",
    "volts_per_div": 0.1,
    "offset": 0.0,
    "seconds_per_div": 0.001,
    "trigger_level": 0.15,
    "trigger_slope": "rising",
    "trigger_timeout": 5.0,
    "max_samples": 16384,
}


class HybridScope(SDS804XDriver):
    # Apply bench-only settings while using the real scope driver.
    def configure_channel(self, channel, *, enabled=None, coupling=None,
                          volts_per_div=None, offset=None):
        return super().configure_channel(
            SCOPE_SETTINGS["channel"], enabled=True, coupling=SCOPE_SETTINGS["coupling"],
            volts_per_div=SCOPE_SETTINGS["volts_per_div"], offset=SCOPE_SETTINGS["offset"],
        )

    def set_timebase(self, seconds_per_div):
        return super().set_timebase(SCOPE_SETTINGS["seconds_per_div"])

    def configure_edge_trigger(self, channel, *, level, slope="rising"):
        return super().configure_edge_trigger(
            SCOPE_SETTINGS["channel"], level=SCOPE_SETTINGS["trigger_level"],
            slope=SCOPE_SETTINGS["trigger_slope"],
        )

    def read_waveform(self, channel, *, trigger_timeout=10.0, max_samples=None):
        return super().read_waveform(
            SCOPE_SETTINGS["channel"], trigger_timeout=SCOPE_SETTINGS["trigger_timeout"],
            max_samples=SCOPE_SETTINGS["max_samples"],
        )

env_file = run.REPO_ROOT / ".env"
load_dotenv(env_file)
# Keep these bench settings tied to the checkout's chosen configuration.
configured = dotenv_values(env_file)
required = (
    "FPAA_HYBRID_COMPILER", "ANALOG_DEMO_SCOPE_USB", "ANALOG_DEMO_JOB_ROOT",
    "ANALOG_DEMO_PS", "ANALOG_DEMO_SCRIPT",
)
for key in required:
    value = configured.get(key)
    if not value:
        raise SystemExit(f"Missing {key} in .env.")
    os.environ[key] = value
if os.environ["FPAA_HYBRID_COMPILER"] != "ad2":
    raise SystemExit("This launcher expects FPAA_HYBRID_COMPILER=ad2.")
os.environ.pop("ANALOG_DEMO_SCOPE_HOST", None)
os.environ["ANALOG_DEMO_PI"] = "mock-pi"
if not Path(os.environ["ANALOG_DEMO_JOB_ROOT"]).is_dir():
    raise SystemExit("ANALOG_DEMO_JOB_ROOT is not a directory.")
for key in ("ANALOG_DEMO_PS", "ANALOG_DEMO_SCRIPT"):
    if not Path(os.environ[key]).is_file():
        raise SystemExit(f"{key} is not an existing file.")

marker = _default_state_dir() / "recovery-required.json"
if sys.argv[1:] == ["--check-config"]:
    print("Loaded .env before selecting AD2 mode. USBTMC selected and LAN cleared.")
    print("Compiler paths exist.")
    print("Temporary scope settings:", SCOPE_SETTINGS)
    print("Effective OPENAI_API_KEY:", "present" if os.environ.get("OPENAI_API_KEY") else "empty")
    print(f"Recovery marker: {'present' if marker.exists() else 'absent'} ({marker})")
    raise SystemExit(0)
if marker.exists():
    raise SystemExit(f"Compiler recovery is pending: {marker}")

args = run.parse_args()
if args.llm.startswith("openai/") and not os.environ.get("OPENAI_API_KEY"):
    raise SystemExit("Set OPENAI_API_KEY in the shell or private .env before launching.")

label = (
    "HYBRID integration: real AD2 export, mocked Pi, independent USBTMC scope signal. "
    "Scores do not measure FPAA behavior."
)

class MockPi:
    def __init__(self, *, host, remote_python):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def load_configuration(self, path):
        read_ahf(path)
        return PiKaStatus(cfgflg_b=True, activate=True, err_b=True)

load_checks = run.load_checks

def load_hybrid_checks(config):
    config.task.instructions += (
        f"\n\n{label}\n"
        "Submit the unchanged seed first. On the second attempt edit at least one "
        "allowed numeric setting in circuit.json and resubmit. The independent "
        "waveform will not respond to the edit."
    )
    checks = load_checks(config)
    module = checks["analog_synthesis.py"]
    module.RemotePiKaController = MockPi
    module.SDS804XDriver = HybridScope
    save = module.save_evidence
    check = module.check

    def save_hybrid(iter_dir, *, record, source=None, waveform=None, receipt=None):
        hybrid_record = {
            **record,
            "evidence": "hybrid",
            "waveform_source": "independent_scope_signal",
            "pi_programming": "mock",
            "scope_settings": SCOPE_SETTINGS.copy(),
            "compiler_backend": (receipt or {}).get("backend"),
            "acquisition_id": waveform.acquisition_id if waveform is not None else None,
        }
        save(iter_dir, record=hybrid_record, source=source, waveform=waveform, receipt=receipt)

    def check_hybrid(state, input):
        result = check(state, input)
        return result.model_copy(update={"feedback": f"{label}\n{result.feedback}"})

    module.save_evidence = save_hybrid
    module.check = check_hybrid
    return checks

with patch.object(run, "load_checks", load_hybrid_checks):
    run.run_experiment(args)
