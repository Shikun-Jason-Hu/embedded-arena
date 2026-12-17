# File: sds804x.py
# Purpose: Acquire triggered Siglent records and convert ADC codes to volts.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Ethernet and USBTMC driver for the Siglent SDS804X HD oscilloscope."""

import math
import socket
import struct
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

import numpy as np
from numpy.typing import NDArray

from ._scpi import SCPIError, _make_connection

# EN11G, waveform descriptor table and Python waveform example.
_TIMEBASE_SECONDS = (
    200e-12, 500e-12, 1e-9, 2e-9, 5e-9, 10e-9, 20e-9, 50e-9, 100e-9, 200e-9,
    500e-9, 1e-6, 2e-6, 5e-6, 10e-6, 20e-6, 50e-6, 100e-6, 200e-6, 500e-6,
    1e-3, 2e-3, 5e-3, 10e-3, 20e-3, 50e-3, 100e-3, 200e-3, 500e-3,
    1, 2, 5, 10, 20, 50, 100, 200, 500, 1000,
)
_MAX_SAMPLES = 50_000_000  # Absolute descriptor cap before any stricter profile limit.
_MEASUREMENTS = frozenset({"PKPK", "MAX", "MIN", "AMPL", "MEAN", "RMS", "FREQ", "PER"})
_TRIGGER_STATES = {"ARM", "READY", "TRIG'D"}  # Transient states allowed before STOP.


class AcquisitionTimeout(SCPIError):
    """The scope did not finish the single acquisition before the deadline."""


@dataclass(frozen=True, eq=False)
class Waveform:
    """One channel record with matching one-dimensional float64 time and voltage arrays."""

    time: NDArray[np.float64]
    voltage: NDArray[np.float64]
    channel: int
    sample_interval: float  # Seconds between adjacent samples.
    acquisition_id: str  # Host ID shared by all channels from one trigger.
    # Preserve the binary preamble so the host can audit the probe scale
    # associated with these samples even after the scope resumes acquisition.
    descriptor: bytes = b""

    @property
    def sample_count(self) -> int:
        """Number of samples in this record."""
        return len(self.time)


@dataclass(frozen=True)
class _Preamble:
    """Describe one channel's raw sample count, signed storage format and calibration. The
    driver scales codes to volts and builds timestamps in seconds from the origin and
    interval.
    """
    count: int
    dtype: str
    volts_per_code: float
    voltage_offset: float
    sample_interval: float
    time_origin: float


def _decode_preamble(data: bytes, channel: int) -> _Preamble:
    """Return scaling metadata for a one-based channel from WAVEDESC bytes. Raise SCPIError
    for a mismatched source or unusable sample geometry.
    """
    if len(data) < 346 or not data.startswith(b"WAVEDESC"):
        raise SCPIError("Missing or truncated Siglent waveform descriptor")
    # Decode little-endian descriptor fields before requesting any waveform samples.
    count = struct.unpack_from("<i", data, 116)[0]
    scale, offset, codes_per_div = struct.unpack_from("<fff", data, 156)
    adc_bits = struct.unpack_from("<h", data, 172)[0]
    interval, delay = struct.unpack_from("<fd", data, 176)
    timebase = struct.unpack_from("<h", data, 324)[0]
    probe = struct.unpack_from("<f", data, 328)[0]
    source = struct.unpack_from("<h", data, 344)[0]
    # WAVEDESC numbers inputs from zero while SCPI channels start at one.
    if source != channel - 1:
        raise SCPIError(f"Waveform descriptor did not identify channel {channel}")
    if not (0 < count <= _MAX_SAMPLES and 0 < adc_bits <= 16
            and 0 <= timebase < len(_TIMEBASE_SECONDS)):
        raise SCPIError("Invalid waveform sample count, ADC width, or timebase")
    if not all(math.isfinite(v) for v in (scale, offset, codes_per_div, interval, delay, probe)):
        raise SCPIError("Non-finite waveform scaling metadata")
    if min(scale, codes_per_div, interval, probe) <= 0:
        raise SCPIError("Invalid waveform scaling metadata")
    # Apply the probe ratio to gain and offset. The origin precedes delay by five divisions.
    return _Preamble(
        count, "<i2" if adc_bits > 8 else "i1", scale / codes_per_div * probe,
        offset * probe, interval, delay - 5 * _TIMEBASE_SECONDS[timebase],
    )


def _channel(channel: int) -> int:
    """Return a one-based scope channel or raise ValueError outside integer channels 1
    through 4.
    """
    if type(channel) is not int or channel not in range(1, 5):
        raise ValueError("channel must be an integer from 1 to 4")
    return channel


def _number(value: float, *, positive: bool = False) -> str:
    """Format a finite SCPI value, raising ValueError for zero or negative values when
    positive is required.
    """
    if not math.isfinite(value) or (positive and value <= 0):
        requirement = "a finite positive number" if positive else "a finite number"
        raise ValueError(f"Expected {requirement}")
    return format(value, ".15g")


class SDS804XDriver:
    """Control an SDS804X HD over TCP or USBTMC. Use exclusive access to the scope.

    The driver owns one SCPI transport. Its lock serializes local callers
    but cannot prevent another client or front-panel changes. Closing the
    connection does not restore channel settings."""

    def __init__(
        self,
        host: str | None = None,
        *,
        usb_resource: str | None = None,
        port: int = 5025,
        timeout: float = 5.0,
        socket_factory: Callable[..., socket.socket] = socket.create_connection,
    ) -> None:
        """Select an Ethernet host or a USB VISA resource. Timeout is in seconds."""
        _number(timeout, positive=True)
        self._scpi = _make_connection(host, port, timeout, socket_factory, usb_resource)
        self._lock = Lock()  # Serialize command sequences that change shared scope state.

    def connect(self) -> None:
        """Open the instrument connection."""
        with self._lock:
            self._scpi.connect()

    def close(self) -> None:
        """Release the connection. Repeated calls are safe."""
        with self._lock:
            self._scpi.close()

    def __enter__(self) -> "SDS804XDriver":
        """Connect to the instrument and return this driver for the duration of the context."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        """Close the driver on context exit while preserving an exception from the caller."""
        if exc_type is None:
            self.close()
        else:
            with suppress(SCPIError):
                self.close()

    def identify(self) -> str:
        """Return the instrument's manufacturer, model, serial, and firmware response."""
        with self._lock:
            return self._scpi.query("*IDN?")

    def configure_channel(
        self, channel: int, *, enabled: bool | None = None, coupling: str | None = None,
        volts_per_div: float | None = None, offset: float | None = None,
        probe_attenuation: float | None = None, impedance_ohm: int | None = None,
    ) -> None:
        """Apply selected settings to a one-based analog channel.

        Omitted options leave instrument settings unchanged. Supply a positive
        probe ratio, volts per division and offset in volts. Coupling accepts
        AC, DC or GND. Only 1 MOhm is supported when impedance is specified.
        Validation raises ValueError before sending the command sequence."""
        prefix = f":CHAN{_channel(channel)}"
        commands = []
        if probe_attenuation is not None:
            attenuation = float(_number(probe_attenuation, positive=True))
            commands.append(f"{prefix}:PROB VAL,{attenuation:.6E}")
        if impedance_ohm is not None:
            if impedance_ohm != 1_000_000:
                raise ValueError("SDS804X requires a 1 MOhm input")
            commands.append(f"{prefix}:IMP ONEMeg")
        if coupling is not None:
            coupling = coupling.upper()
            if coupling not in {"AC", "DC", "GND"}:
                raise ValueError("coupling must be AC, DC, or GND")
            commands.append(f"{prefix}:COUP {coupling}")
        if volts_per_div is not None:
            commands.append(f"{prefix}:SCAL {_number(volts_per_div, positive=True)}")
        if offset is not None:
            commands.append(f"{prefix}:OFFS {_number(offset)}")
        if enabled is not None:
            commands.append(f"{prefix}:SWIT {'ON' if enabled else 'OFF'}")
        with self._lock:
            for command in commands:
                self._scpi.write(command)

    def set_timebase(self, seconds_per_div: float) -> None:
        """Set the main horizontal scale in seconds per division."""
        with self._lock:
            self._scpi.write(f":TIM:SCAL {_number(seconds_per_div, positive=True)}")

    def configure_edge_trigger(self, channel: int, *, level: float, slope: str = "rising") -> None:
        """Configure the analog edge trigger source, voltage threshold, and slope."""
        source = _channel(channel)
        threshold = _number(level)
        slopes = {"rising": "RIS", "falling": "FALL", "alternate": "ALT"}
        if slope not in slopes:
            raise ValueError("slope must be rising, falling, or alternate")
        with self._lock:
            self._scpi.write(":TRIG:TYPE EDGE")
            self._scpi.write(f":TRIG:EDGE:SOUR C{source}")
            self._scpi.write(f":TRIG:EDGE:SLOP {slopes[slope]}")
            self._scpi.write(f":TRIG:EDGE:LEV {threshold}")

    def measure(self, channel: int, item: str) -> float:
        """Enable item on channel and return its finite numeric reading.

        Unknown items raise ValueError. An unavailable or malformed reading
        raises SCPIError. Use stopped_measurements for paired retries."""
        source = _channel(channel)
        item = item.upper()
        if item not in _MEASUREMENTS:
            raise ValueError(f"item must be one of {', '.join(sorted(_MEASUREMENTS))}")
        with self._lock:
            self._scpi.write(f":MEAS:SIMP:SOUR C{source}")
            self._scpi.write(f":MEAS:SIMP:ITEM {item},ON")
            response = self._scpi.query(f":MEAS:SIMP:VAL? {item}")
        try:
            value = float(response)
        except ValueError as exc:
            raise SCPIError(f"Invalid {item} measurement: {response!r}") from exc
        if not math.isfinite(value):
            raise SCPIError(f"Invalid {item} measurement: {response!r}")
        return value

    def verify_settings(self, settings: dict) -> dict[str, str]:
        """Return raw channel, timebase and trigger replies for the requested settings.

        Accept abbreviated SCPI enums and raise SCPIError on a mismatch."""
        channel = _channel(settings["channel"])
        prefix = f"CHAN{channel}"
        # Compare physical scale and trigger settings against the host profile.
        expected = {
            f"{prefix}:PROB": settings["probe_attenuation"],
            f"{prefix}:IMP": "ONEM",
            f"{prefix}:COUP": settings["coupling"],
            f"{prefix}:SCAL": settings["volts_per_div"],
            f"{prefix}:OFFS": settings["offset_v"],
            "TIM:SCAL": settings["seconds_per_div"],
            "TRIG:TYPE": "EDGE",
            "TRIG:EDGE:SOUR": f"C{channel}",
            "TRIG:EDGE:LEV": settings["trigger_level_v"],
            "TRIG:EDGE:SLOP": {"rising": "RIS", "falling": "FALL", "alternate": "ALT"}[
                settings["trigger_slope"]
            ],
        }
        with self._lock:
            actual = {key: self._scpi.query(f":{key}?").strip() for key in expected}
        for key, value in expected.items():
            observed = actual[key]
            if isinstance(value, str):
                matches = observed.upper().startswith(value)
            else:
                matches = math.isclose(float(observed), value, rel_tol=1e-6)
            if not matches:
                raise SCPIError(f"{key} returned {observed}, expected {value}")
        return actual

    def run_continuous(self) -> None:
        """Resume live acquisition for settling or post-score presentation."""
        with self._lock:
            self._scpi.write(":TRIG:MODE AUTO")

    def is_stopped(self) -> bool:
        """Read trigger state without disturbing the current record."""
        with self._lock:
            return self._scpi.query(":TRIG:STAT?").upper() == "STOP"

    def stopped_measurements(self, channel: int, *, attempts: int, retry_s: float) -> dict:
        """Poll both scalars on a single stopped acquisition, never rearming the scope.

        The scope may return `****` while computing a value. Retry the pair
        only for that sentinel. Check STOP around each pair to detect a resumed
        acquisition and reject malformed or nonpositive readings immediately.
        """
        source = _channel(channel)
        if not 1 <= attempts <= 100 or not 0 <= retry_s <= 5:
            raise ValueError("Invalid measurement retry settings")

        def require_stop():
            """Raise SCPIError if the scope left STOP during the scalar measurement sequence."""
            if self._scpi.query(":TRIG:STAT?").upper() != "STOP":
                raise SCPIError("Acquisition resumed during native measurements")

        with self._lock:
            require_stop()
            self._scpi.write(f":MEAS:SIMP:SOUR C{source}")
            for item in ("FREQ", "PKPK"):
                self._scpi.write(f":MEAS:SIMP:ITEM {item},ON")
            for attempt in range(1, attempts + 1):
                require_stop()
                values = [
                    self._scpi.query(f":MEAS:SIMP:VAL? {item}").strip() for item in ("FREQ", "PKPK")
                ]
                require_stop()
                if "****" not in values:
                    try:
                        frequency, vpp = map(float, values)
                    except ValueError as exc:
                        raise SCPIError(f"Invalid measurements {values}") from exc
                    if not all(math.isfinite(x) and x > 0 for x in (frequency, vpp)):
                        raise SCPIError(f"Invalid measurements {values}")
                    return {
                        "native_frequency_hz": frequency,
                        "native_vpp": vpp,
                        "native_attempts": attempt,
                    }
                if attempt < attempts:
                    time.sleep(retry_s)
        raise SCPIError("Measurements unavailable on stopped record")

    def read_waveform(
        self, channel: int, *, trigger_timeout: float = 10.0, max_samples: int | None = None
    ) -> Waveform:
        """Return one channel from a single trigger within trigger_timeout seconds.

        Forward max_samples to read_waveforms so the same transfer limit
        and AcquisitionTimeout handling apply to single-channel callers."""
        return self.read_waveforms(
            (channel,), trigger_timeout=trigger_timeout, max_samples=max_samples
        )[channel]

    def read_waveforms(
        self,
        channels: Iterable[int],
        *,
        trigger_timeout: float = 10.0,
        max_samples: int | None = None,
    ) -> dict[int, Waveform]:
        """Trigger once and return a channel-to-Waveform mapping for one stopped record.

        Supply distinct enabled channels and a trigger_timeout in seconds.
        max_samples limits each record before allocation. Invalid arguments
        raise ValueError, a missed trigger raises AcquisitionTimeout and
        inconsistent instrument state or transfer errors raise SCPIError."""
        if max_samples is not None:
            if type(max_samples) is not int or max_samples <= 0:
                raise ValueError("max_samples must be a positive integer or None")
        requested = tuple(_channel(channel) for channel in channels)
        if not requested or len(set(requested)) != len(requested):
            raise ValueError("Provide at least one channel and no duplicates")
        _number(trigger_timeout, positive=True)
        with self._lock:
            for channel in requested:
                if self._scpi.query(f":CHAN{channel}:SWIT?").upper() not in {"ON", "1"}:
                    raise SCPIError(f"Enable channel {channel} before acquiring its waveform")
            # Disable segmented acquisition so every channel refers to the same trigger.
            self._scpi.write(":ACQ:SEQ OFF")
            self._scpi.write(":ACQ:TYPE NORM")
            self._scpi.write(":TRIG:MODE SING")
            try:
                self._wait_for_trigger(trigger_timeout)
            # Attempt to disarm while preserving the original trigger timeout.
            except AcquisitionTimeout:
                with suppress(SCPIError):
                    self._scpi.write(":TRIG:STOP")
                raise

            self._scpi.write(":WAV:BYT LSB")
            capture_id = uuid4().hex  # Correlates records locally, independent of the scope firmware.
            records = {channel: self._fetch_waveform(channel, capture_id, max_samples=max_samples ) for channel in requested}
            if self._scpi.query(":TRIG:STAT?").upper() != "STOP":
                raise SCPIError("Scope resumed acquisition during waveform readout")
            return records

    def _wait_for_trigger(self, timeout: float) -> None:
        """Poll until STOP within timeout seconds. Raise AcquisitionTimeout at the deadline
        or SCPIError on an unexpected state.
        """
        deadline = time.monotonic() + timeout
        while True:
            state = self._scpi.query(":TRIG:STAT?").upper()
            if state == "STOP":
                return
            if state not in _TRIGGER_STATES:
                raise SCPIError(f"Unexpected single-trigger state: {state!r}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AcquisitionTimeout("Timed out waiting for single acquisition")
            time.sleep(min(0.05, remaining))

    def _fetch_waveform(self, channel: int, capture_id: str, max_samples: int | None = None) -> Waveform:
        """Decode a stopped channel using its WAVEDESC timing and voltage scales.

        Enforce the sample budget before allocating the record. Transfer chunks
        respect both the scope point limit and the transport byte budget, which
        depends on whether each ADC code occupies one or two bytes.
        """
        self._scpi.write(f":WAV:SOUR C{channel}")
        self._scpi.write(":WAV:STAR 0")
        self._scpi.write(":WAV:INT 1")
        descriptor = self._scpi.query_block(":WAV:PRE?", 4096)
        preamble = _decode_preamble(descriptor, channel)
        if max_samples is not None and preamble.count > max_samples:
            raise SCPIError(
                f"Waveform contains {preamble.count} samples, "
                f"exceeding the limit of {max_samples}"
            )
        dtype = np.dtype(preamble.dtype)
        self._scpi.write(f":WAV:WIDT {'WORD' if dtype.itemsize == 2 else 'BYTE'}")
        response = self._scpi.query(":WAV:MAXP?")
        try:
            max_points = int(response)
        except ValueError as exc:
            raise SCPIError(f"Invalid maximum waveform transfer size: {response!r}") from exc
        if max_points <= 0:
            raise SCPIError("Maximum waveform transfer size must be positive")
        # Convert the transport byte budget to whole ADC samples.
        block_bytes = self._scpi.preferred_block_bytes
        if block_bytes is not None:
            max_points = min(max_points, block_bytes // dtype.itemsize)

        voltage = np.empty(preamble.count, dtype=np.float64)
        for start in range(0, preamble.count, max_points):
            points = min(max_points, preamble.count - start)
            self._scpi.write(f":WAV:POIN {points}")
            self._scpi.write(f":WAV:STAR {start}")
            byte_count = points * dtype.itemsize
            data = self._scpi.query_block(":WAV:DATA?", byte_count)
            if len(data) != byte_count:
                raise SCPIError(f"Expected {byte_count} waveform bytes, received {len(data)}")
            voltage[start:start + points] = np.frombuffer(data, dtype=dtype)
        # Apply calibration once after assembling every chunk in sample order.
        voltage *= preamble.volts_per_code
        voltage -= preamble.voltage_offset
        timestamps = np.arange(preamble.count, dtype=np.float64)
        timestamps *= preamble.sample_interval
        timestamps += preamble.time_origin
        return Waveform(timestamps, voltage, channel, preamble.sample_interval, capture_id, descriptor)
