# File: sdg1022x.py
# Purpose: Configure and verify the optional bench signal generator.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Ethernet and USBTMC driver for basic waveforms on the Siglent SDG1022X."""

import logging
import math
import socket
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock

from ._scpi import SCPIError, _make_connection

logger = logging.getLogger(__name__)

_WAVEFORMS = {"SINE", "SQUARE", "RAMP"}
MIN_FREQUENCY_HZ = 1.0
MAX_FREQUENCY_HZ = 100_000.0
MIN_AMPLITUDE_VPP = 0.01
MAX_AMPLITUDE_VPP = 1.0
MAX_ABSOLUTE_VOLTAGE = 1.0


@dataclass(frozen=True)
class WaveformSettings:
    """Basic waveform type, frequency in Hz, amplitude in Vpp, offset in V, phase in degrees."""

    waveform: str
    frequency_hz: float
    amplitude_vpp: float
    offset_v: float
    phase_deg: float


def _channel(channel: int) -> str:
    """Return the SCPI source name for channel 1 or 2, rejecting other inputs with
    ValueError.
    """
    if type(channel) is not int or channel not in (1, 2):
        raise ValueError("channel must be 1 or 2")
    return f"C{channel}"


def _validate(settings: WaveformSettings) -> None:
    """Raise ValueError if waveform settings exceed the driver limits, including the combined
    offset and peak excursion.
    """
    if settings.waveform not in _WAVEFORMS:
        raise ValueError("waveform must be SINE, SQUARE, or RAMP")
    if not MIN_FREQUENCY_HZ <= settings.frequency_hz <= MAX_FREQUENCY_HZ:
        raise ValueError(f"frequency must be {MIN_FREQUENCY_HZ:g} to {MAX_FREQUENCY_HZ:g} Hz")
    if not MIN_AMPLITUDE_VPP <= settings.amplitude_vpp <= MAX_AMPLITUDE_VPP:
        raise ValueError(f"amplitude must be {MIN_AMPLITUDE_VPP:g} to {MAX_AMPLITUDE_VPP:g} Vpp")
    # The largest absolute excursion includes both DC bias and half the Vpp.
    if not abs(settings.offset_v) + settings.amplitude_vpp / 2 <= MAX_ABSOLUTE_VOLTAGE:
        raise ValueError(
            f"absolute offset plus half the amplitude must be at most {MAX_ABSOLUTE_VOLTAGE:g} V"
        )
    if not 0 <= settings.phase_deg <= 360:
        raise ValueError("phase must be 0 to 360 degrees")


def _reply_fields(response: str, expected_header: str) -> list[str]:
    """Check the expected SCPI header and return normalized comma-separated fields. Raise
    SCPIError on a mismatched reply.
    """
    header, _, payload = response.partition(" ")
    if header.upper() != expected_header or not payload:
        raise SCPIError(f"Unexpected reply to {expected_header}?: {response!r}")
    return [part.strip().upper() for part in payload.split(",")]


class SDG1022XDriver:
    """Configure basic TCP or USBTMC outputs with independent channels and exclusive control.

    The configured map holds the last verified request for each channel.
    Track outputs separately until OFF is confirmed so a failed enable
    transaction can still be followed by a shutdown attempt on close."""

    def __init__(
        self, host: str | None = None, *, usb_resource: str | None = None,
        port: int = 5025, timeout: float = 5.0,
        socket_factory: Callable[..., socket.socket] = socket.create_connection,
    ) -> None:
        """Select a TCP host and port or USB resource with a timeout in seconds. Retain the
        socket factory for TCP and start with no verified channels.
        """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        self._scpi = _make_connection(host, port, timeout, socket_factory, usb_resource)
        self._lock = Lock()  # Keep interlock checks and output commands together.
        self._configured: dict[str, WaveformSettings] = {}  # Requests eligible for revalidation.
        self._possibly_enabled: set[str] = set()  # Channels awaiting confirmed OFF.

    def connect(self) -> None:
        """Connect without changing either channel."""
        with self._lock:
            self._scpi.connect()

    def close(self) -> None:
        """Disable outputs enabled through this driver, then close the connection."""
        with self._lock:
            try:
                failures = []
                # Retry shutdown for any output whose final state remains uncertain.
                for source in sorted(self._possibly_enabled):
                    try:
                        self._disable(source)
                    except SCPIError as exc:
                        failures.append(f"{source}: {exc}")
                if failures:
                    raise SCPIError("Could not confirm output off for " + "; ".join(failures))
            finally:
                self._configured.clear()
                self._scpi.close()

    def __enter__(self) -> "SDG1022XDriver":
        """Connect to the instrument and return this driver for the duration of the context."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        """Close the driver on context exit while preserving an exception from the caller."""
        try:
            self.close()
        except SCPIError:
            if exc_type is None:
                raise
            logger.exception("Could not cleanly close SDG1022X session")

    def identify(self) -> str:
        """Return the raw manufacturer, model, serial number, and firmware response."""
        with self._lock:
            return self._scpi.query("*IDN?")

    def _output_state(self, source: str) -> tuple[str, dict[str, str]]:
        """Query source and return its output state and option map. Raise SCPIError on
        malformed readback.
        """
        fields = _reply_fields(self._scpi.query(f"{source}:OUTP?"), f"{source}:OUTP")
        state, *options = fields
        if state not in {"ON", "OFF"} or len(options) % 2:
            raise SCPIError(f"Invalid {source} output state")
        return state, dict(zip(options[::2], options[1::2]))

    def _disable(self, source: str) -> None:
        """Request OFF for source and clear its shutdown obligation only after confirming the
        state.
        """
        self._scpi.write(f"{source}:OUTP OFF")
        if self._output_state(source)[0] != "OFF":
            raise SCPIError(f"{source} still reports output enabled")
        self._possibly_enabled.discard(source)

    def configure_waveform(
        self, channel: int, *, waveform: str, frequency_hz: float, amplitude_vpp: float,
        offset_v: float = 0.0, phase_deg: float = 0.0,
    ) -> WaveformSettings:
        """Disable the output, configure a basic waveform for Hi-Z, and verify readback."""
        source = _channel(channel)
        settings = WaveformSettings(
            waveform.upper(), frequency_hz, amplitude_vpp, offset_v, phase_deg
        )
        _validate(settings)
        with self._lock:
            self._configured.pop(source, None)
            self._disable(source)
            for command in ("MDWV", "SWWV", "BTWV"):
                self._scpi.write(f"{source}:{command} STATE,OFF")
            self._scpi.write(f"{source}:CMBN OFF")
            self._scpi.write(f"{source}:HARM HARMSTATE,OFF")
            self._scpi.write(f"{source}:OUTP LOAD,HZ")
            self._scpi.write(f"{source}:OUTP PLRT,NOR")
            for key, value in (
                ("WVTP", settings.waveform), ("FRQ", f"{frequency_hz:.12g}"),
                ("AMP", f"{amplitude_vpp:.12g}"), ("OFST", f"{offset_v:.12g}"),
                ("PHSE", f"{phase_deg:.12g}"),
            ):
                self._scpi.write(f"{source}:BSWV {key},{value}")
            actual = self._verify_settings(source, settings)
            self._configured[source] = settings
            return actual

    def _verify_settings(self, source: str, requested: WaveformSettings) -> WaveformSettings:
        """Return the measured settings for source after checking output state, load,
        polarity and agreement with requested values. Raise SCPIError on unacceptable
        readback.
        """
        state, options = self._output_state(source)
        if state != "OFF" or options.get("LOAD") != "HZ" or options.get("PLRT") != "NOR":
            raise SCPIError(f"{source} must report output off, Hi-Z load, and normal polarity")
        fields = _reply_fields(self._scpi.query(f"{source}:BSWV?"), f"{source}:BSWV")
        if len(fields) % 2:
            raise SCPIError(f"Invalid {source} waveform readback")
        # Pair the alternating SCPI keys and values before stripping unit suffixes.
        parameters = dict(zip(fields[::2], fields[1::2]))
        try:
            actual = WaveformSettings(
                parameters["WVTP"], float(parameters["FRQ"].removesuffix("HZ")),
                float(parameters["AMP"].removesuffix("V")),
                float(parameters["OFST"].removesuffix("V")),
                float(parameters["PHSE"]),
            )
            _validate(actual)
        except (KeyError, ValueError) as exc:
            raise SCPIError(f"Invalid or out-of-limit {source} waveform readback: {exc}") from exc

        phase_delta = (actual.phase_deg - requested.phase_deg + 180) % 360 - 180
        if (
            actual.waveform != requested.waveform
            or abs(phase_delta) > 0.01
            or any(
                not math.isclose(measured, expected, rel_tol=1e-4, abs_tol=1e-6)
                for measured, expected in (
                    (actual.frequency_hz, requested.frequency_hz),
                    (actual.amplitude_vpp, requested.amplitude_vpp),
                    (actual.offset_v, requested.offset_v),
                )
            )
        ):
            raise SCPIError(f"{source} waveform readback differs from requested settings")
        return actual

    def enable_output(self, channel: int) -> None:
        """Enable an output only after rechecking its basic waveform and load."""
        source = _channel(channel)
        with self._lock:
            if source in self._possibly_enabled:
                self._disable(source)
            if source not in self._configured:
                raise SCPIError(f"Configure {source} before enabling output")
            self._verify_settings(source, self._configured[source])
            # Register the channel before sending ON in case the confirmation is lost.
            self._possibly_enabled.add(source)
            try:
                self._scpi.write(f"{source}:OUTP ON")
                if self._output_state(source)[0] != "ON":
                    raise SCPIError(f"{source} did not confirm output enabled")
            except BaseException:
                try:
                    self._disable(source)
                except SCPIError:
                    logger.exception("Could not confirm %s output off after enable failed", source)
                raise

    def disable_output(self, channel: int) -> None:
        """Turn off a channel and confirm the reported output state."""
        with self._lock:
            self._disable(_channel(channel))

    def output_enabled(self, channel: int) -> bool:
        """Read the instrument's current output state for the channel."""
        with self._lock:
            return self._output_state(_channel(channel))[0] == "ON"
