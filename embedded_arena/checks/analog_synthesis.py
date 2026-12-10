from pathlib import Path
from typing import Any
import numpy as np
import json

from schemas import CheckResult, RunState, StrictBaseModel
from embedded_arena.hardware.analog.sds804x import Waveform
from embedded_arena.hardware.analog.measurements import calculate_peak_to_peak, calculate_frequency
from embedded_arena.hardware.analog.fpaa.pika import PiKaStatus
from checks.common import existing_file


class Input(StrictBaseModel):
    circuit_path: str
    demo_profile: str


def load_profile(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def read_candidate(
    state: RunState,
    relative_path: str,
    profile: dict[str, Any],
) -> tuple[bytes, dict[str, Any]]:
    path, error =  existing_file(state, relative_path)
    if path is None:
        raise ValueError(error)
    raw_byte = path.read_bytes()
    circuit = json.loads(raw_byte)
    modules = circuit["modules"]
    osci = modules [0]
    amp = modules[1]

    frequency = osci["params"]["frequency_setting"]
    gain = amp["params"]["gain_setting"]

    osc_profile = profile["ad2"]["osc"]
    amp_profile = profile["ad2"]["amp"]

    if not (osc_profile["min"] <= frequency <= osc_profile["max"]):
        raise ValueError("Freqency out of bound")
    if not (amp_profile["min"] <= gain <= amp_profile["max"]):
        raise ValueError("Gain out of bound")
    
    return raw_byte, circuit


def program_and_capture(
    ahf: Path,
    *,
    profile: dict[str, Any],
    pi_host: str,
    remote_python: str,
    scope_host: str | None,
    usb_resource: str | None,
) -> tuple[PiKaStatus, Waveform]:
    pass


def evaluate_waveform(
    waveform: Waveform,
    *,
    profile: dict[str, Any],
) -> dict[str, Any]:
    amplitude = float(calculate_peak_to_peak(waveform.voltage))
    frequency = float(calculate_frequency(waveform.time,waveform.voltage))
    objective = profile["objective"]
    f_error = abs(frequency-objective["target_frequency_hz"])
    vpp_error = abs(amplitude - objective["target_vpp_v"])
    f_score = max(0, 1-f_error/objective["frequency_zero_error_hz"])
    vpp_score = max (0 , 1- vpp_error /objective["vpp_zero_error_v"])
    score = (f_score + vpp_score) / 2.0
    passed = (f_error <= objective["frequency_tolerance_hz"] and vpp_error <= objective["vpp_tolerance_v"])
    return {
        "valid": True, # To do : check the validation 
        "frequency_hz": frequency,
        "vpp_v": amplitude,
        "frequency_error_hz": f_error,
        "vpp_error_v": vpp_error,
        "score": score,
        "passed": passed,
        "reason": None,
    }

def save_evidence(
    iter_dir: Path,
    *,
    record: dict[str, Any],
    source: bytes | None = None,
    waveform: Waveform | None = None,
    receipt: dict[str, Any] | None = None,
) -> None:
    result_path = iter_dir / "iter_result.json"
    iter_dir.mkdir(parents=True, exist_ok=True)
    if source is not None:
        (iter_dir / "circuit.json").write_bytes(source)
    if waveform is not None:
        np.savez_compressed( iter_dir/ "waveform.npz", time_s=waveform.time,voltage_v=waveform.voltage )
    if receipt is not None:
        with  (iter_dir /"compile-result.json").open("w", encoding="utf-8") as file:
            json.dump(receipt, file, indent=2, allow_nan=False)
    if result_path.exists():
        with result_path.open("r", encoding="utf-8") as file:
                result = json.load(file)
    else:
        result = {}

    result["analog_demo"] = record

    with result_path.open("w", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)
    


def check(state: RunState, input: Input) -> CheckResult:
    pass