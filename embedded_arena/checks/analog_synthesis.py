"""Compile and evaluate a fixed-topology PiKa oscillator on the physical bench.

The agent edits a sandbox copy of the seed and submits its path. The Arena host
supplies the verified profile, invokes the Windows AD2 worker and sends the
validated AHF to the Pi over SSH. The host reads the scope independently over
SCPI and returns measured values and a normalized score through Arena feedback.
"""

import json
import math
import os
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import numpy as np
from checks.common import existing_file
from exceptions import ExperimentSetupError
from schemas import CheckResult, RunState, StrictBaseModel

from embedded_arena.hardware.analog import acquisition, compiler
from embedded_arena.hardware.analog.measurements import calculate_frequency, calculate_peak_to_peak
from embedded_arena.hardware.analog.sds804x import Waveform

SUPPORTS_HOLD = True  # Allow the runner to retain a passing session.
ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "data/analog/oscillator-demo-buggy.json"  # Reference topology for every trial.


class Input(StrictBaseModel):
    # Pair the agent's submitted path with the benchmark's host-side profile.

    circuit_path: str  # Sandbox-relative candidate submitted by the agent.
    demo_profile: str  # Repository-relative calibration path supplied by YAML.


def load_profile(path: Path) -> dict[str, Any]:
    """Check the shared compiler, acquisition and scoring assumptions.

    Each zero-score error must exceed its pass tolerance so a near miss can
    still give the agent useful feedback. Invalid profiles abort setup.

    Return the validated profile. Missing or inconsistent settings raise
    ExperimentSetupError.

    Args:
        path: Host path to the oscillator profile JSON.
    """
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
        # Reject nonfinite JSON numbers before comparing physical limits.
        json.dumps(profile, allow_nan=False)
        # Check the fixed chip type and module ranges against the supported topology.
        ad2, scope, objective = profile["ad2"], profile["scope"], profile["objective"]
        if (
            profile["verified"] is not True
            or profile["schema_version"] != 1
            or not profile["profile_id"]
            or ad2["chip_type"] != 9
            or ad2["master_clock_hz"] <= 0
            or not ad2["amp"]["in_contact"]
            or any(ad2[k]["min"] >= ad2[k]["max"] for k in ("osc", "amp"))
        ):
            raise ValueError("Invalid AN231E04 configuration")
        if (
            scope["channel"] != 1
            or scope["coupling"] != "DC"
            or type(scope["max_samples"]) is not int
            or scope["max_samples"] < 2
            or scope["safe_min_v"] >= scope["safe_max_v"]
            or min(scope["io_timeout_s"], scope["trigger_timeout_s"]) <= 0
        ):
            raise ValueError("Invalid scope settings")
        # Each score must reach zero outside its inclusive pass band.
        for metric, unit in (("frequency", "hz"), ("vpp", "v")):
            if (
                not 0
                < objective[f"{metric}_tolerance_{unit}"]
                < objective[f"{metric}_zero_error_{unit}"]
            ):
                raise ValueError(f"Invalid {metric} scoring scale")
        return profile
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ExperimentSetupError(f"Invalid FPAA profile {path}: {exc}") from exc


def preflight(config, params):
    """Run before model initialization. Do not compile, reset or program the Pi.

    Even a configuration-only run opens and configures the physical scope.
    For the Pi this checks only that a host is configured. The SSH session
    and exclusive board lock are deferred until a compiled design is ready.

    Invalid setup raises ExperimentSetupError before the first trial.

    Args:
        config: Arena configuration including sandbox permissions and seed files.
        params: Check settings containing the repository-relative demo_profile.
    """
    # Only the original circuit belongs in the agent's network-isolated workspace.
    files = config.environment.files
    if (
        config.environment.permissions.network
        or len(files) != 1
        or files[0].dst != "circuit.json"
        or (ROOT / files[0].src).resolve() != SEED
    ):
        raise ExperimentSetupError("Expected only the original circuit in an offline sandbox")
    profile = load_profile(ROOT / params["demo_profile"])
    try:
        scope = profile["scope"]
        if (
            scope["continuous_acquisition_s"] <= 0
            or scope["settle_s"] < 0
            or type(scope["native_attempts"]) is not int
            or not 1 <= scope["native_attempts"] <= 100
            or not 0 <= scope["native_retry_s"] <= 5
            or scope["max_sample_interval_s"] <= 0
            or scope["max_vpp_difference_v"] <= 0
            or not scope["voltage_guard_v"][0] < 0 < scope["supply_v"] < scope["voltage_guard_v"][1]
        ):
            raise ValueError("Invalid acquisition timing or voltage guard")
        # Validate host prerequisites before opening a measurement session.
        compiler.check_environment()
        if not os.getenv("ANALOG_DEMO_PI"):
            raise ValueError("Missing ANALOG_DEMO_PI")
        with acquisition.configured_scope(profile["scope"]) as (_, identity, settings):
            print(f"FPAA scope {identity}  {settings}", flush=True)
    except Exception as exc:
        raise ExperimentSetupError(f"FPAA preflight failed: {exc}") from exc


def _unique_keys(pairs):
    """Reject ambiguous settings before JSON decoding discards duplicate keys.

    Return a dictionary from pairs, raising ValueError on duplicate keys.
    """
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate circuit key")
    return result


def read_candidate(state: RunState, relative_path: str, profile: dict) -> tuple[bytes, dict]:
    """Return exact submission bytes for evidence and a bounded circuit for AD2.

    Substitute the two allowed scalars into a fresh seed before comparing
    the full structure. This also catches extra modules and rewired contacts.

    Invalid input raises ValueError. File access errors propagate as OSError.

    Args:
        state: Current trial state with sandbox, iteration index and run metadata.
        relative_path: Candidate filename relative to the sandbox root.
        profile: Host profile with AD2 limits, scope calibration and scoring targets.
    """
    if relative_path != "circuit.json":
        raise ValueError("Submit circuit.json")
    path, error = existing_file(state, relative_path)
    if path is None:
        raise ValueError(error)
    # Read one byte past the limit so a truncated document cannot pass validation.
    with path.open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Circuit exceeds 8 KiB")
    circuit = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys)
    # Apply the allowed settings to a trusted copy before comparing the entire circuit.
    expected = json.loads(SEED.read_text())
    try:
        for index, (name, key) in enumerate(
            (("osc", "frequency_setting"), ("amp", "gain_setting"))
        ):
            value = circuit["modules"][index]["params"][key]
            limits = profile["ad2"][name]
            # Explicit types exclude booleans, which Python otherwise treats as integers.
            if type(value) not in (int, float) or not limits["min"] <= value <= limits["max"]:
                raise ValueError(f"{key} outside allowed range")
            expected["modules"][index]["params"][key] = value
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Invalid oscillator circuit") from exc
    if circuit != expected or type(circuit["schema_version"]) is not int:
        raise ValueError("Only frequency_setting and gain_setting may change")
    return raw, circuit


def evaluate_waveform(waveform: Waveform, *, profile: dict) -> dict:
    """Score the dominant non-DC FFT bin and peak-to-peak sample range.

    Each absolute error reduces its component linearly to zero. The mean
    gives partial credit, but passing requires both inclusive tolerances.
    An invalid acquisition has no usable metrics and aborts the live check.

    Return a mapping of validity, measured values, absolute errors, score and pass status.

    Args:
        waveform: Channel record with time in seconds and voltage in volts.
        profile: Host profile with AD2 limits, scope calibration and scoring targets.
    """
    scope, objective = profile["scope"], profile["objective"]
    t, v, dt = waveform.time, waveform.voltage, waveform.sample_interval
    # Keep absent measurements distinct from a valid signal with a zero score.
    invalid = {
        "valid": False,
        "passed": False,
        "score": 0.0,
        "frequency_hz": None,
        "vpp_v": None,
        "frequency_error_hz": None,
        "vpp_error_v": None,
    }
    if (
        waveform.channel != scope["channel"]
        or t.ndim != 1
        or t.shape != v.shape
        or not 2 <= t.size <= scope["max_samples"]
        or not math.isfinite(dt)
        or dt <= 0
        or not np.isfinite(t).all()
        or not np.isfinite(v).all()
        or not np.allclose(np.diff(t), dt, rtol=1e-6, atol=0)
    ):
        return dict(invalid, reason="Invalid samples or timebase")
    # Use the same finite, uniform record for both objective components.
    amplitude = calculate_peak_to_peak(v)
    frequency = float(calculate_frequency(t, v))
    # Headroom excursions are diagnostic for the deliberately clipped starting circuit.
    # The physical profile separately specifies its abnormal-voltage guard.
    low, high = scope.get("voltage_guard_v", (scope["safe_min_v"], scope["safe_max_v"]))
    if (
        amplitude < scope["min_signal_vpp_v"]
        or np.percentile(v, 0.1) < low
        or np.percentile(v, 99.9) > high
        or not scope["frequency_min_hz"] <= frequency <= scope["frequency_max_hz"]
        # Require enough cycles and samples per cycle. The FFT bin spacing
        # 1 / (N * dt) must also be finer than the frequency pass tolerance.
        or frequency * t.size * dt < scope["min_cycles"]
        or frequency * dt * scope["min_samples_per_cycle"] > 1
        or 1 / (t.size * dt) >= objective["frequency_tolerance_hz"]
    ):
        return dict(invalid, reason="Outside calibrated measurement limits")
    f_error = abs(frequency - objective["target_frequency_hz"])
    vpp_error = abs(amplitude - objective["target_vpp_v"])
    # Clamp each component separately so a large miss cannot erase the other score.
    f_score = max(0, 1 - f_error / objective["frequency_zero_error_hz"])
    vpp_score = max(0, 1 - vpp_error / objective["vpp_zero_error_v"])
    passed = (
        f_error <= objective["frequency_tolerance_hz"] and vpp_error <= objective["vpp_tolerance_v"]
    )
    return {
        "valid": True,
        "frequency_hz": frequency,
        "vpp_v": amplitude,
        "frequency_error_hz": f_error,
        "vpp_error_v": vpp_error,
        "score": (f_score + vpp_score) / 2,
        "passed": passed,
        "reason": None,
    }


def save_evidence(
    iter_dir: Path,
    *,
    record: dict,
    source: bytes | None = None,
    waveform: Waveform | None = None,
    receipt: dict | None = None,
) -> None:
    """Update the analog evidence while preserving other Arena result fields.

    Save available artifacts first, then atomically replace the JSON record
    so a failed later stage can be traced to the last published milestone.

    Missing optional artifacts are skipped. I/O failures raise OSError and nonfinite JSON
    values raise ValueError.

    Args:
        iter_dir: Host directory for this iteration's evidence.
        record: Analog result to publish in iter_result.json.
        source: Original submission bytes, if available.
        waveform: Optional trace to save alongside the result.
        receipt: Worker response to archive, if available.
    """
    path = iter_dir / "iter_result.json"
    iter_dir.mkdir(parents=True, exist_ok=True)
    if source is not None:
        (iter_dir / "circuit.json").write_bytes(source)
    if waveform is not None:
        np.savez_compressed(
            iter_dir / "waveform.npz", time_s=waveform.time, voltage_v=waveform.voltage
        )
    if receipt is not None:
        (iter_dir / "compile-result.json").write_text(
            json.dumps(receipt, indent=2, allow_nan=False)
        )
    # Replace only this check's evidence in the shared iteration summary.
    result = json.loads(path.read_text()) if path.exists() else {}
    result["analog_demo"] = record
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2, allow_nan=False))
    tmp.replace(path)


def _compile(directory, circuit, profile, profile_path):
    """Trace AD2 process identities around the isolated Windows compiler job.

    Even a valid receipt cannot establish that the workstation returned to
    its prior process state. A changed snapshot blocks programming the Pi.

    Return the published AHF and receipt as CompiledAHF. Unsafe process state raises
    RuntimeError. Worker failures propagate as CompileFailure.

    Args:
        directory: Host iteration directory for hardware artifacts and timing events.
        circuit: Validated oscillator topology and parameter settings.
        profile: Host profile with AD2 limits, scope calibration and scoring targets.
        profile_path: Host path to the profile staged for the Windows worker.
    """
    # Bind the candidate snapshot to the host profile before launching AD2.
    request = compiler.make_request(circuit, profile_id=profile["profile_id"])
    before = compiler.ad2_processes()
    if len(before) == 1 or any(row.endswith(" True") for row in before):
        raise RuntimeError("An AD2 process may be in use")
    start = time.perf_counter()
    try:
        compiled = compiler.compile_circuit(
            request,
            job_root=Path(os.environ["ANALOG_DEMO_JOB_ROOT"]),
            script=Path(os.environ["ANALOG_DEMO_SCRIPT"]),
            profile_path=profile_path,
            powershell=Path(os.environ["ANALOG_DEMO_PS"]),
            expected_build=profile["ad2"]["build"],
            destination=directory / "design.ahf",
        )
    finally:
        # Retain process evidence even if the worker raises before returning a receipt.
        after = compiler.ad2_processes()
        acquisition.trace(
            directory,
            "compile",
            seconds=time.perf_counter() - start,
            request_id=request["request_id"],
            ad2_before=before,
            ad2_after=after,
        )
    if before != after:
        raise RuntimeError("AD2 process identities changed. Verify cleanup before retrying.")
    return compiled


def check(state: RunState, input: Input) -> CheckResult:
    """Measure the original seed on iteration zero and each subsequent proposal.

    A valid miss returns feedback for the next iteration. Compilation, capture
    and measurement failures inside the hardware phase raise ExperimentSetupError
    so the agent cannot mistake a bench fault for a poor circuit score.

    Return a CheckResult with score, success and feedback. Invalid submissions can raise
    ValueError before hardware setup.

    Args:
        state: Current trial state with sandbox, iteration index and run metadata.
        input: Candidate path and host profile selected for this check.
    """
    profile_path = (ROOT / input.demo_profile).resolve()
    profile = load_profile(profile_path)
    index = state.iteration_index
    directory = Path(state.metadata["output_dir"]) / f"trial_{state.trial_index}" / f"iter_{index}"
    directory.mkdir(parents=True, exist_ok=True)
    source, circuit = read_candidate(state, input.circuit_path, profile)
    save_evidence(directory, record={"status": "submitted"}, source=source)
    # Compare decoded values so JSON formatting cannot invalidate the baseline.
    if index == 0 and circuit != json.loads(SEED.read_text()):
        raise ExperimentSetupError("The first submission must be the original circuit")
    try:
        compiled = _compile(directory, circuit, profile, profile_path)
        save_evidence(directory, record={"status": "compiled"}, receipt=compiled.receipt)
        # Keep both devices open through scoring and release them on every failure.
        with ExitStack() as sessions:
            wave, data, scope, pi = acquisition.capture(sessions, compiled.path, profile["scope"])
            result = evaluate_waveform(wave, profile=profile)
            save_evidence(
                directory,
                record={
                    **result,
                    "evidence": "physical",
                    "acquisition_id": wave.acquisition_id,
                    "scope": data,
                },
            )
            # Record invalid captures for diagnosis before aborting the evaluation.
            if not result["valid"]:
                raise RuntimeError(result["reason"])
            presentation = state.metadata.get("presentation_stack")
            if result["passed"] and presentation is not None:
                # Transfer ownership before the local stack exits. LIFO ordering
                # runs the presentation hook while both devices are still open.
                presentation.enter_context(sessions.pop_all())
                presentation.enter_context(acquisition.present(scope, pi, directory))
    except Exception as exc:
        # Preserve worker diagnostics when a failed compile produced a receipt.
        if isinstance(exc, compiler.CompileFailure) and exc.receipt:
            save_evidence(directory, record={"status": "compile_error"}, receipt=exc.receipt)
        acquisition.trace(directory, "error", message=str(exc))
        raise ExperimentSetupError(f"FPAA evaluation failed: {exc}") from exc

    fo = circuit["modules"][0]["params"]["frequency_setting"]
    gain = circuit["modules"][1]["params"]["gain_setting"]
    candidate = f"Measured candidate: Fo={fo:g} kHz, G={gain:g} V/V."
    print(
        f"\nIteration {index + 1}/{state.config.task.iterations}  |  "
        f"{'PASS' if result['passed'] else 'FAIL'}  |  Score {result['score']:.4f}\n"
        f"  {candidate}\n"
        f"  Waveform   {result['frequency_hz'] / 1000:.3f} kHz    {result['vpp_v']:.4f} Vpp\n"
        f"  Scope CH1  {data['native_frequency_hz'] / 1000:.3f} kHz    {data['native_vpp']:.4f} Vpp",
        flush=True,
    )
    obj = profile["objective"]
    f, df = obj["target_frequency_hz"], obj["frequency_tolerance_hz"]
    v, dv = obj["target_vpp_v"], obj["vpp_tolerance_v"]
    # Report waveform-derived values and targets to the agent in matching units.
    feedback = (
        f"{candidate}\nPass bands: {(f - df) / 1000:g}–{(f + df) / 1000:g} kHz and {v - dv:g}–{v + dv:g} Vpp.\n"
        f"Frequency: {result['frequency_hz']} Hz\nTarget frequency: {f} Hz\n"
        f"Vpp: {result['vpp_v']} V\nTarget Vpp: {v} V\n"
        f"Score: {result['score']}\nPassed: {result['passed']}"
    )
    return CheckResult(
        success=result["passed"], score=result["score"], score_unit="normalized", feedback=feedback
    )
