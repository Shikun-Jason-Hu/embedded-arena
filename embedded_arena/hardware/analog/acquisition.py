"""Physical PiKa acquisition and optional post-run presentation.

The Pi worker owns SPI and GPIO. The host owns the Siglent connection and
coordinates programming, settling and a single triggered record. Both sessions
belong to the caller's ExitStack so scoring can finish before hardware release.
"""

import json
import os
import struct
import time
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .fpaa.remote import RemotePiKaController
from .measurements import calculate_frequency
from .sds804x import SDS804XDriver, Waveform


def trace(directory: Path, stage: str, **fields) -> None:
    """Append a stage event beside the AHF, retaining progress across later failures.

    Invalid JSON values raise TypeError or ValueError. Log writes can raise OSError.

    Args:
        directory: Host iteration directory for hardware artifacts and timing events.
        stage: Name of the hardware operation being recorded.
        **fields: Additional JSON event fields with finite numeric values.
    """
    with (directory / "hardware-timing.jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps(dict(stage=stage, **fields), allow_nan=False), file=log)


@contextmanager
def configured_scope(settings: dict):
    """Apply and verify the same settings at preflight and before programming.

    Yield the connected driver, identity and verified readback. A model mismatch raises
    RuntimeError. SCPIError reports instrument failures.

    Args:
        settings: Scope profile with channel, trigger, timing and voltage limits.
    """
    # Choose the host's TCP or USB connection independently of the Pi SSH session.
    with SDS804XDriver(
        host=os.getenv("ANALOG_DEMO_SCOPE_HOST") or None,
        usb_resource=os.getenv("ANALOG_DEMO_SCOPE_USB") or None,
        timeout=settings["io_timeout_s"],
    ) as scope:
        identity = scope.identify()
        if settings["idn_model"] not in identity:
            raise RuntimeError(f"Unexpected scope {identity}")
        channel = settings["channel"]
        # Set input loading and probe scale before configuring the trigger level.
        scope.configure_channel(
            channel,
            enabled=True,
            coupling=settings["coupling"],
            volts_per_div=settings["volts_per_div"],
            offset=settings["offset_v"],
            probe_attenuation=settings["probe_attenuation"],
            impedance_ohm=settings["impedance_ohm"],
        )
        scope.configure_edge_trigger(
            channel, level=settings["trigger_level_v"], slope=settings["trigger_slope"]
        )
        scope.set_timebase(settings["seconds_per_div"])
        # Read back settings before handing the live driver to the caller.
        yield scope, identity, scope.verify_settings(settings)


def require_active(status):
    """Require ACTIVATE high with both active-low configuration and error flags clear.

    Raise RuntimeError if any of the three status lines reads low.

    Args:
        status: Raw PiKa logic levels returned by the board controller.
    """
    if not (status.cfgflg_b and status.activate and status.err_b):
        raise RuntimeError(f"PiKa is not active: {status}")


@contextmanager
def present(scope, pi, directory):
    """Wait only on normal exit, after Arena has published the passing summary.

    Resume the live display on entry. If publication raises, the exception
    propagates through the yield and skips the wait loop. On normal exit,
    Ctrl+C ends the hold and lets the outer stack release the Pi and scope.

    Yield control for summary publication. Resume or activation failures raise
    RuntimeError. The caller retains ownership of both sessions.

    Args:
        scope: Open scope session borrowed from the capture stack.
        pi: Connected PiKa controller retaining the remote board lock.
        directory: Host iteration directory for hardware artifacts and timing events.
    """
    scope.run_continuous()
    time.sleep(0.5)
    # Check that the display resumed before announcing a live demonstration.
    if scope.is_stopped():
        raise RuntimeError("Scope did not resume continuous acquisition")
    trace(directory, "continuous_acquisition")
    yield
    require_active(pi.get_status())
    print("PASS — Physical waveform active.", flush=True)
    print("Press Ctrl+C to release the FPAA and close the demonstration.", flush=True)
    try:
        # Poll pins without reloading the design or changing the frozen scoring evidence.
        while True:
            time.sleep(2)
            require_active(pi.get_status())
    except KeyboardInterrupt:
        print("\nReleasing the FPAA.", flush=True)


def capture(
    sessions: ExitStack, ahf: Path, settings: dict
) -> tuple[Waveform, dict, SDS804XDriver, RemotePiKaController]:
    """Program the board and collect waveform and scalar evidence from one record.

    Register the scope before opening SSH so partial setup unwinds safely.
    Verify the board before settling, then allow continuous acquisition
    before arming the single trigger. Keep the record stopped through scalar
    queries so the Vpp comparison refers to the downloaded samples.

    Args:
        sessions: Caller-owned stack that releases the Pi and scope in reverse order.
        ahf: Verified host configuration file beside the capture artifacts.
        settings: Scope profile with channel, trigger, timing and voltage limits.

    Returns:
        The waveform, evidence metrics and live scope and Pi handles. The
        caller may retain the stack for presentation after a passing check.

    Invalid activation or measurements raise RuntimeError. Instrument, SSH and evidence
    write failures propagate to the calling check.
    """
    directory = ahf.parent
    scope, identity, readback = sessions.enter_context(configured_scope(settings))
    trace(directory, "scope_verified", identity=identity, settings=readback)
    # Reserve the board only after verifying the measurement path.
    pi = sessions.enter_context(
        RemotePiKaController(
            host=os.environ["ANALOG_DEMO_PI"],
            remote_python=os.getenv("ANALOG_DEMO_PI_PYTHON") or "python3",
        )
    )
    trace(directory, "pi_connected")
    # Check the returned pin levels before waiting for the circuit to settle.
    status = pi.load_configuration(ahf)
    trace(directory, "pi_program", status=asdict(status), ahf=str(ahf))
    require_active(status)
    time.sleep(settings["settle_s"])
    start = time.perf_counter()  # Capture duration excludes board settling.
    scope.run_continuous()
    time.sleep(settings["continuous_acquisition_s"])
    # Arm a single acquisition after the continuous acquisition window.
    wave = scope.read_waveform(
        settings["channel"],
        trigger_timeout=settings["trigger_timeout_s"],
        max_samples=settings["max_samples"],
    )
    trace(
        directory,
        "capture",
        seconds=time.perf_counter() - start,
        acquisition_id=wave.acquisition_id,
    )
    # Preserve the actual acquisition even if the following scalar queries fail.
    v = wave.voltage
    np.savez_compressed(directory / "waveform.npz", time_s=wave.time, voltage_v=v)
    (directory / "wavedesc.bin").write_bytes(wave.descriptor)
    # WAVEDESC stores probe attenuation as a little-endian float at byte 328.
    # Check the record itself before trusting its voltage scale for scoring.
    # WAVEDESC byte 328 records the probe ratio used to scale this trace.
    probe = struct.unpack_from("<f", wave.descriptor, 328)[0]
    if probe != settings["probe_attenuation"] or not np.isfinite(v).all():
        raise RuntimeError("Invalid waveform or probe attenuation")
    # Read the instrument's scalars before any command can rearm the trigger.
    data = scope.stopped_measurements(
        wave.channel, attempts=settings["native_attempts"], retry_s=settings["native_retry_s"]
    )
    # Record both frequency estimates for diagnosis. Only Vpp has a configured
    # native-versus-derived agreement threshold in this acquisition path.
    # Pair independent waveform estimates with native readings in the same evidence file.
    data.update(
        identity=identity,
        settings=scope.verify_settings(settings),
        probe=probe,
        acquisition_id=wave.acquisition_id,
        sample_interval=wave.sample_interval,
        count=wave.sample_count,
        pi_status=asdict(status),
        derived_frequency_hz=float(calculate_frequency(wave.time, v)),
        derived_vpp=float(np.ptp(v)),
        minimum=float(v.min()),
        maximum=float(v.max()),
        mean=float(v.mean()),
        outside_headroom=float(
            np.mean((v < settings["safe_min_v"]) | (v > settings["safe_max_v"]))
        ),
    )
    (directory / "scope.json").write_text(json.dumps(data, indent=2, allow_nan=False))
    trace(directory, "scope_metrics", **data)
    # Reject a resumed acquisition or insufficient time resolution before scoring.
    if not scope.is_stopped() or wave.sample_interval > settings["max_sample_interval_s"]:
        raise RuntimeError("Invalid stopped acquisition or sampling interval")
    # Cross-check Vpp against the trace. The native frequency is diagnostic.
    if abs(data["native_vpp"] - data["derived_vpp"]) > settings["max_vpp_difference_v"]:
        raise RuntimeError("Native and waveform Vpp disagree")
    # Check the central voltage separately from transient headroom excursions.
    if not 0 <= np.median(v) <= settings["supply_v"]:
        raise RuntimeError("Abnormal output voltage")
    return wave, data, scope, pi
