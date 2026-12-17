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
_MAX_SAMPLES = 50_000_000  # Absolute limit before the optional benchmark cap.
_MEASUREMENTS = frozenset({"PKPK", "MAX", "MIN", "AMPL", "MEAN", "RMS", "FREQ", "PER"})
_TRIGGER_STATES = {"ARM", "READY", "TRIG'D"}  # Allowed states while waiting for STOP.


class AcquisitionTimeout(SCPIError):
    """The scope did not finish the single acquisition before the deadline."""


@dataclass(frozen=True, eq=False)
class Waveform:
    """One channel record with matching one-dimensional float64 time and voltage arrays.

    Attributes:
        time: Sample timestamps in seconds relative to the descriptor origin.
        voltage: Probe-scaled sample values in volts.
        channel: One-based scope input.
        sample_interval: Seconds between adjacent samples.
        acquisition_id: Host ID shared by channels from one trigger.
        descriptor: Original WAVEDESC bytes, empty for records without metadata.
    """

    time: NDArray[np.float64]
    voltage: NDArray[np.float64]
    channel: int
    sample_interval: float
    acquisition_id: str
    # Preserve the binary preamble so the host can audit the probe scale
    # associated with these samples even after the scope resumes acquisition.
    descriptor: bytes = b""

    @property
    def sample_count(self) -> int:
        """Number of samples in this record."""
        return len(self.time)


@dataclass(frozen=True)
class _Preamble:
    """Hold the storage format and calibration decoded from one channel descriptor.

    Attributes:
        count: Number of ADC samples in the record.
        dtype: NumPy signed byte or little-endian word encoding.
        volts_per_code: Probe-adjusted gain in volts per ADC count.
        voltage_offset: Voltage subtracted after scaling the codes.
        sample_interval: Seconds between samples.
        time_origin: Timestamp of the first sample in seconds.
    """
    count: int
    dtype: str
    volts_per_code: float
    voltage_offset: float
    sample_interval: float
    time_origin: float


def _decode_preamble(data: bytes, channel: int) -> _Preamble:
    """Validate WAVEDESC and derive the voltage and time scales for one channel.

    Return a calibrated _Preamble. Invalid metadata or a mismatched channel raises
    SCPIError.

    Args:
        data: Raw little-endian WAVEDESC bytes.
        channel: Scope input number from 1 through 4.
    """
    if len(data) < 346 or not data.startswith(b"WAVEDESC"):
        raise SCPIError("Missing or truncated Siglent waveform descriptor")
    # Read the little-endian fields needed to size and calibrate the transfer.
    count = struct.unpack_from("<i", data, 116)[0]
    scale, offset, codes_per_div = struct.unpack_from("<fff", data, 156)
    adc_bits = struct.unpack_from("<h", data, 172)[0]
    interval, delay = struct.unpack_from("<fd", data, 176)
    timebase = struct.unpack_from("<h", data, 324)[0]
    probe = struct.unpack_from("<f", data, 328)[0]
    source = struct.unpack_from("<h", data, 344)[0]
    # WAVEDESC numbers channels from zero, while SCPI starts at one.
    if source != channel - 1:
        raise SCPIError(f"Waveform descriptor did not identify channel {channel}")
    # Check dimensions and scale factors before allocating the waveform.
    if not (0 < count <= _MAX_SAMPLES and 0 < adc_bits <= 16
            and 0 <= timebase < len(_TIMEBASE_SECONDS)):
        raise SCPIError("Invalid waveform sample count, ADC width, or timebase")
    if not all(math.isfinite(v) for v in (scale, offset, codes_per_div, interval, delay, probe)):
        raise SCPIError("Non-finite waveform scaling metadata")
    if min(scale, codes_per_div, interval, probe) <= 0:
        raise SCPIError("Invalid waveform scaling metadata")
    # The first sample is five horizontal divisions before the trigger delay.
    return _Preamble(
        count, "<i2" if adc_bits > 8 else "i1", scale / codes_per_div * probe,
        offset * probe, interval, delay - 5 * _TIMEBASE_SECONDS[timebase],
    )


def _channel(channel: int) -> int:
    """Return channel if it is an integer from 1 through 4 or raise ValueError."""
    if type(channel) is not int or channel not in range(1, 5):
        raise ValueError("channel must be an integer from 1 to 4")
    return channel


def _number(value: float, *, positive: bool = False) -> str:
    """Format a finite number for SCPI transmission.

    Return a decimal string or raise ValueError if the numeric constraint fails.

    Args:
        value: Number to encode in the outgoing command.
        positive: Require a value strictly greater than zero.
    """
    if not math.isfinite(value) or (positive and value <= 0):
        requirement = "a finite positive number" if positive else "a finite number"
        raise ValueError(f"Expected {requirement}")
    return format(value, ".15g")


class SDS804XDriver:
    """Control an SDS804X HD over TCP or USBTMC. Use exclusive access to the scope.

    The driver owns one SCPI connection. Its lock keeps trigger and transfer sequences
    together within this instance. Closing releases the transport and leaves the scope
    settings in place.
    """

    def __init__(
        self,
        host: str | None = None,
        *,
        usb_resource: str | None = None,
        port: int = 5025,
        timeout: float = 5.0,
        socket_factory: Callable[..., socket.socket] = socket.create_connection,
    ) -> None:
        """Select an Ethernet host or a USB VISA resource. Timeout is in seconds.

        Invalid timeout, target selection or USB resource syntax raises ValueError.

        Args:
            host: TCP hostname or IP address, omitted for USB.
            usb_resource: USB VISA INSTR name, omitted for TCP.
            port: TCP port for SCPI commands.
            timeout: I/O timeout in seconds.
            socket_factory: Callable opening a TCP socket from an address and timeout.
        """
        _number(timeout, positive=True)
        self._scpi = _make_connection(host, port, timeout, socket_factory, usb_resource)
        self._lock = Lock()  # Serialize operations on the shared scope state.

    def connect(self) -> None:
        """Open the instrument connection.

        Connection failures raise SCPIError.
        """
        with self._lock:
            self._scpi.connect()

    def close(self) -> None:
        """Release the connection. Repeated calls are safe.

        Unsuccessful cleanup raises SCPIError.
        """
        with self._lock:
            self._scpi.close()

    def __enter__(self) -> "SDS804XDriver":
        """Return the connected driver or raise SCPIError if opening the session fails."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        """Close the driver without suppressing an exception from the context body.

        Raise SCPIError on cleanup failure only when no earlier exception is active.

        Args:
            exc_type: Exception class on failure, otherwise None.
            exc_value: Exception instance on failure, otherwise None.
            traceback: Traceback supplied by the context manager protocol.
        """
        if exc_type is None:
            self.close()
        else:
            with suppress(SCPIError):
                self.close()

    def identify(self) -> str:
        """Return the instrument's manufacturer, model, serial, and firmware response.

        An unsuccessful identity query raises SCPIError.
        """
        with self._lock:
            return self._scpi.query("*IDN?")

    def configure_channel(
        self, channel: int, *, enabled: bool | None = None, coupling: str | None = None,
        volts_per_div: float | None = None, offset: float | None = None,
        probe_attenuation: float | None = None, impedance_ohm: int | None = None,
    ) -> None:
        """Configure an analog channel. Scale is in volts/division and offset in volts.

        Omitted options leave their settings unchanged. Invalid parameters raise
        ValueError before transmission. Instrument I/O failures raise SCPIError.

        Args:
            channel: Scope input number from 1 through 4.
            enabled: Channel display and acquisition enable flag.
            coupling: Input coupling mode, AC, DC or GND.
            volts_per_div: Vertical scale in volts per division.
            offset: Vertical offset in volts.
            probe_attenuation: Positive probe attenuation ratio.
            impedance_ohm: Input resistance in ohms. Only 1 MΩ is accepted.
        """
        prefix = f":CHAN{_channel(channel)}"
        # Build and validate the entire channel update before sending any writes.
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
        """Set the main horizontal scale in seconds per division.

        Invalid scales raise ValueError. Write failures raise SCPIError.

        Args:
            seconds_per_div: Positive horizontal scale in seconds per division.
        """
        with self._lock:
            self._scpi.write(f":TIM:SCAL {_number(seconds_per_div, positive=True)}")

    def configure_edge_trigger(self, channel: int, *, level: float, slope: str = "rising") -> None:
        """Configure the analog edge trigger source, voltage threshold, and slope.

        Invalid channels, slopes or levels raise ValueError. Write failures raise
        SCPIError.

        Args:
            channel: Scope input number from 1 through 4.
            level: Trigger threshold in volts.
            slope: Edge selection, rising, falling or alternate.
        """
        source = _channel(channel)
        threshold = _number(level)
        # Map profile names to the instrument's abbreviated trigger modes.
        slopes = {"rising": "RIS", "falling": "FALL", "alternate": "ALT"}
        if slope not in slopes:
            raise ValueError("slope must be rising, falling, or alternate")
        with self._lock:
            self._scpi.write(":TRIG:TYPE EDGE")
            self._scpi.write(f":TRIG:EDGE:SOUR C{source}")
            self._scpi.write(f":TRIG:EDGE:SLOP {slopes[slope]}")
            self._scpi.write(f":TRIG:EDGE:LEV {threshold}")

    def measure(self, channel: int, item: str) -> float:
        """Read a scalar from the scope's simple measurement subsystem.

        Return a finite reading in the selected item's units. Invalid requests raise
        ValueError and invalid replies raise SCPIError.

        Args:
            channel: Scope input number from 1 through 4.
            item: SCPI measurement mnemonic such as FREQ or PKPK.
        """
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
        """Check channel, timebase and trigger readback including abbreviated SCPI enums.

        Return raw replies keyed by SCPI setting. Mismatches raise SCPIError and malformed
        numeric fields can raise ValueError.

        Args:
            settings: Scope profile with channel, trigger, timing and voltage limits.
        """
        channel = _channel(settings["channel"])
        prefix = f"CHAN{channel}"
        # Match the physical input, timebase and trigger to the requested setup.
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
        # Compare enum prefixes and tolerate rounding in numeric readback.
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
        """Resume live acquisition for settling or post-score presentation.

        A failed trigger mode command raises SCPIError.
        """
        with self._lock:
            self._scpi.write(":TRIG:MODE AUTO")

    def is_stopped(self) -> bool:
        """Read trigger state without disturbing the current record.

        Return True for STOP. A failed status query raises SCPIError.
        """
        with self._lock:
            return self._scpi.query(":TRIG:STAT?").upper() == "STOP"

    def stopped_measurements(self, channel: int, *, attempts: int, retry_s: float) -> dict:
        """Poll both scalars on a single stopped acquisition, never rearming the scope.

        The scope may return `****` while computing a value. Retry the pair
        only for that sentinel. Check STOP around each pair to detect a resumed
        acquisition and reject malformed or nonpositive readings immediately.

        Return frequency in Hz, peak-to-peak voltage in volts and the attempt count.
        Invalid arguments raise ValueError. Missing or invalid readings raise SCPIError.

        Args:
            channel: Scope input number from 1 through 4.
            attempts: Maximum paired queries, from 1 through 100.
            retry_s: Delay between unavailable readings, from 0 to 5 seconds.
        """
        source = _channel(channel)
        if not 1 <= attempts <= 100 or not 0 <= retry_s <= 5:
            raise ValueError("Invalid measurement retry settings")

        def require_stop():
            """Raise SCPIError if the scope has resumed acquisition between scalar queries."""
            if self._scpi.query(":TRIG:STAT?").upper() != "STOP":
                raise SCPIError("Acquisition resumed during native measurements")

        with self._lock:
            require_stop()
            self._scpi.write(f":MEAS:SIMP:SOUR C{source}")
            # Enable both measurements on the same source before polling.
            for item in ("FREQ", "PKPK"):
                self._scpi.write(f":MEAS:SIMP:ITEM {item},ON")
            # Check STOP on both sides of each pair to detect a resumed acquisition.
            for attempt in range(1, attempts + 1):
                require_stop()
                values = [
                    self._scpi.query(f":MEAS:SIMP:VAL? {item}").strip() for item in ("FREQ", "PKPK")
                ]
                require_stop()
                # Retry unavailable readings only. Malformed numbers invalidate the record.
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
        """Trigger a single acquisition and return one channel's waveform.

        Invalid arguments raise ValueError, a missed trigger raises AcquisitionTimeout and
        readout failures raise SCPIError.

        Args:
            channel: Scope input number from 1 through 4.
            trigger_timeout: Seconds allowed for the single trigger to reach STOP.
            max_samples: Optional per-channel sample cap checked before allocation.
        """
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
        """Trigger once and read enabled channels from the same stopped acquisition.

        Return a channel-to-Waveform mapping. Invalid requests raise ValueError, a missed
        trigger raises AcquisitionTimeout and inconsistent records raise SCPIError.

        Args:
            channels: Distinct enabled channel numbers to capture together.
            trigger_timeout: Seconds allowed for the single trigger to reach STOP.
            max_samples: Optional per-channel sample cap checked before allocation.
        """
        if max_samples is not None:
            if type(max_samples) is not int or max_samples <= 0:
                raise ValueError("max_samples must be a positive integer or None")
        # Materialize the channel iterable once so validation and readout agree.
        requested = tuple(_channel(channel) for channel in channels)
        if not requested or len(set(requested)) != len(requested):
            raise ValueError("Provide at least one channel and no duplicates")
        _number(trigger_timeout, positive=True)
        with self._lock:
            # Reject disabled channels before issuing a trigger.
            for channel in requested:
                if self._scpi.query(f":CHAN{channel}:SWIT?").upper() not in {"ON", "1"}:
                    raise SCPIError(f"Enable channel {channel} before acquiring its waveform")
            # Use a single unsegmented record for all requested channels.
            self._scpi.write(":ACQ:SEQ OFF")
            self._scpi.write(":ACQ:TYPE NORM")
            self._scpi.write(":TRIG:MODE SING")
            try:
                self._wait_for_trigger(trigger_timeout)
            except AcquisitionTimeout:
                # Disarm if possible without masking the original trigger timeout.
                with suppress(SCPIError):
                    self._scpi.write(":TRIG:STOP")
                raise

            # Match the byte order expected by the descriptor decoder.
            self._scpi.write(":WAV:BYT LSB")
            capture_id = uuid4().hex  # One host ID per trigger across all channels.
            records = {channel: self._fetch_waveform(channel, capture_id, max_samples=max_samples ) for channel in requested}
            if self._scpi.query(":TRIG:STAT?").upper() != "STOP":
                raise SCPIError("Scope resumed acquisition during waveform readout")
            return records

    def _wait_for_trigger(self, timeout: float) -> None:
        """Poll the trigger state until a single acquisition stops.

        Raise AcquisitionTimeout at the deadline or SCPIError for an unexpected state.

        Args:
            timeout: Maximum wait for STOP in seconds.
        """
        deadline = time.monotonic() + timeout
        while True:
            state = self._scpi.query(":TRIG:STAT?").upper()
            if state == "STOP":
                return
            # Fail immediately on an unknown mode instead of waiting for the deadline.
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

        Return a Waveform in seconds and volts. Oversized or malformed records raise
        SCPIError.

        Args:
            channel: Scope input number from 1 through 4.
            capture_id: Host identifier shared by channels from one trigger.
            max_samples: Optional per-channel sample cap checked before allocation.
        """
        self._scpi.write(f":WAV:SOUR C{channel}")
        # Start at the first sample with no decimation.
        self._scpi.write(":WAV:STAR 0")
        self._scpi.write(":WAV:INT 1")
        descriptor = self._scpi.query_block(":WAV:PRE?", 4096)
        preamble = _decode_preamble(descriptor, channel)
        # Enforce the benchmark limit before allocating or downloading the trace.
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
        # Convert the transport byte budget into whole ADC samples.
        block_bytes = self._scpi.preferred_block_bytes
        if block_bytes is not None:
            max_points = min(max_points, block_bytes // dtype.itemsize)

        voltage = np.empty(preamble.count, dtype=np.float64)
        # Advance in sample units and check each binary reply in bytes.
        for start in range(0, preamble.count, max_points):
            points = min(max_points, preamble.count - start)
            self._scpi.write(f":WAV:POIN {points}")
            self._scpi.write(f":WAV:STAR {start}")
            byte_count = points * dtype.itemsize
            data = self._scpi.query_block(":WAV:DATA?", byte_count)
            if len(data) != byte_count:
                raise SCPIError(f"Expected {byte_count} waveform bytes, received {len(data)}")
            voltage[start:start + points] = np.frombuffer(data, dtype=dtype)
        # Apply probe-adjusted gain and offset once to the assembled record.
        voltage *= preamble.volts_per_code
        voltage -= preamble.voltage_offset
        # Reconstruct sample times from the descriptor rather than host read timing.
        timestamps = np.arange(preamble.count, dtype=np.float64)
        timestamps *= preamble.sample_interval
        timestamps += preamble.time_origin
        return Waveform(timestamps, voltage, channel, preamble.sample_interval, capture_id, descriptor)
