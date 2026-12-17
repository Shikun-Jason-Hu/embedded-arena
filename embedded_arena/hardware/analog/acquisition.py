# File: acquisition.py
# Purpose: Coordinate PiKa programming, scope acquisition and live presentation.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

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
    """Append a stage event beside the AHF, retaining progress across later failures."""
    with (directory / "hardware-timing.jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps(dict(stage=stage, **fields), allow_nan=False), file=log)


@contextmanager
def configured_scope(settings: dict):
    """Apply the profile settings at preflight and before programming.

    Yield the connected scope, identification string and SCPI readback.
    A model mismatch raises RuntimeError. The context closes the connection
    on exit, including when configuration or readback fails."""
    with SDS804XDriver(
        host=os.getenv("ANALOG_DEMO_SCOPE_HOST") or None,
        usb_resource=os.getenv("ANALOG_DEMO_SCOPE_USB") or None,
        timeout=settings["io_timeout_s"],
    ) as scope:
        identity = scope.identify()
        if settings["idn_model"] not in identity:
            raise RuntimeError(f"Unexpected scope {identity}")
        channel = settings["channel"]
        # Apply the probe ratio and input loading before setting the trigger voltage.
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
        # Evaluate readback before yielding so a mismatch closes the scope immediately.
        yield scope, identity, scope.verify_settings(settings)


def require_active(status):
    """Raise RuntimeError unless ACTIVATE, CFGFLG_B and ERR_B all read high."""
    if not (status.cfgflg_b and status.activate and status.err_b):
        raise RuntimeError(f"PiKa is not active: {status}")


@contextmanager
def present(scope, pi, directory):
    """Wait only on normal exit, after Arena has published the passing summary.

    Resume the live display on entry. If publication raises, the exception
    propagates through the yield and skips the wait loop. On normal exit,
    Ctrl+C ends the hold and lets the outer stack release the Pi and scope.
    """
    scope.run_continuous()
    time.sleep(0.5)
    if scope.is_stopped():
        raise RuntimeError("Scope did not resume continuous acquisition")
    trace(directory, "continuous_acquisition")
    yield
    require_active(pi.get_status())
    print("PASS — Physical waveform active.", flush=True)
    print("Press Ctrl+C to release the FPAA and close the demonstration.", flush=True)
    try:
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
        sessions: Caller-owned cleanup stack for both device contexts.
        ahf: Verified host artifact whose parent receives capture evidence.
        settings: Scope profile with channel, timing and validation limits.

    Raises:
        RuntimeError: Activation, acquisition or voltage checks failed.
        OSError: Capture evidence could not be persisted.

    Returns:
        The waveform, evidence metrics and live scope and Pi handles. The
        caller may retain the stack for presentation after a passing check.
    """
    directory = ahf.parent
    scope, identity, readback = sessions.enter_context(configured_scope(settings))
    trace(directory, "scope_verified", identity=identity, settings=readback)
    # Only reserve the remote board after confirming the local measurement path.
    pi = sessions.enter_context(
        RemotePiKaController(
            host=os.environ["ANALOG_DEMO_PI"],
            remote_python=os.getenv("ANALOG_DEMO_PI_PYTHON") or "python3",
        )
    )
    trace(directory, "pi_connected")
    status = pi.load_configuration(ahf)
    trace(directory, "pi_program", status=asdict(status), ahf=str(ahf))
    require_active(status)
    # Exclude the post-programming delay from the timed acquisition window.
    time.sleep(settings["settle_s"])
    start = time.perf_counter()  # Includes continuous acquisition and waveform download.
    scope.run_continuous()
    time.sleep(settings["continuous_acquisition_s"])
    # Switch from free running to a single record shared by all measurements.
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
    probe = struct.unpack_from("<f", wave.descriptor, 328)[0]
    if probe != settings["probe_attenuation"] or not np.isfinite(v).all():
        raise RuntimeError("Invalid waveform or probe attenuation")
    data = scope.stopped_measurements(
        wave.channel, attempts=settings["native_attempts"], retry_s=settings["native_retry_s"]
    )
    # Record both frequency estimates for diagnosis. Only Vpp has a configured
    # native-versus-derived agreement threshold in this acquisition path.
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
    # Reject changes of acquisition state or inadequate time resolution before scoring.
    if not scope.is_stopped() or wave.sample_interval > settings["max_sample_interval_s"]:
        raise RuntimeError("Invalid stopped acquisition or sampling interval")
    if abs(data["native_vpp"] - data["derived_vpp"]) > settings["max_vpp_difference_v"]:
        raise RuntimeError("Native and waveform Vpp disagree")
    # Check the central voltage separately from occasional headroom excursions.
    if not 0 <= np.median(v) <= settings["supply_v"]:
        raise RuntimeError("Abnormal output voltage")
    return wave, data, scope, pi
