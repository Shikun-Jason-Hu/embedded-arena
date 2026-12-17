"""Ethernet and USBTMC driver for basic waveforms on the Siglent SDG1022X."""

import logging
import math
import socket
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock

from ._scpi import SCPIError, _make_connection

logger = logging.getLogger(__name__)

# Driver limits for basic waveforms with a high-impedance load.
_WAVEFORMS = {"SINE", "SQUARE", "RAMP"}
MIN_FREQUENCY_HZ = 1.0
MAX_FREQUENCY_HZ = 100_000.0
MIN_AMPLITUDE_VPP = 0.01
MAX_AMPLITUDE_VPP = 1.0
MAX_ABSOLUTE_VOLTAGE = 1.0


@dataclass(frozen=True)
class WaveformSettings:
    """Basic waveform type, frequency in Hz, amplitude in Vpp, offset in V, phase in degrees.

    The driver checks both the requested values and the instrument readback against the
    same limits before permitting output.
    """

    waveform: str  # Basic shape selected by the WVTP command.
    frequency_hz: float  # Cycles per second.
    amplitude_vpp: float  # Peak-to-peak volts into a high-impedance load.
    offset_v: float  # DC bias in volts.
    phase_deg: float  # Phase in degrees, including both 0 and 360.


def _channel(channel: int) -> str:
    """Return the SCPI source for channel 1 or 2. Other inputs raise ValueError."""
    if type(channel) is not int or channel not in (1, 2):
        raise ValueError("channel must be 1 or 2")
    return f"C{channel}"


def _validate(settings: WaveformSettings) -> None:
    """Raise ValueError if settings exceed the generator's waveform or voltage limits."""
    if settings.waveform not in _WAVEFORMS:
        raise ValueError("waveform must be SINE, SQUARE, or RAMP")
    if not MIN_FREQUENCY_HZ <= settings.frequency_hz <= MAX_FREQUENCY_HZ:
        raise ValueError(f"frequency must be {MIN_FREQUENCY_HZ:g} to {MAX_FREQUENCY_HZ:g} Hz")
    if not MIN_AMPLITUDE_VPP <= settings.amplitude_vpp <= MAX_AMPLITUDE_VPP:
        raise ValueError(f"amplitude must be {MIN_AMPLITUDE_VPP:g} to {MAX_AMPLITUDE_VPP:g} Vpp")
    # Both the DC bias and half the peak-to-peak swing consume voltage headroom.
    if not abs(settings.offset_v) + settings.amplitude_vpp / 2 <= MAX_ABSOLUTE_VOLTAGE:
        raise ValueError(
            f"absolute offset plus half the amplitude must be at most {MAX_ABSOLUTE_VOLTAGE:g} V"
        )
    if not 0 <= settings.phase_deg <= 360:
        raise ValueError("phase must be 0 to 360 degrees")


def _reply_fields(response: str, expected_header: str) -> list[str]:
    """Validate the command header before parsing a generator reply.

    Return normalized comma-separated fields. A missing or mismatched reply raises
    SCPIError.

    Args:
        response: Instrument reply including its command header.
        expected_header: Uppercase SCPI header identifying the requested source and query.
    """
    header, _, payload = response.partition(" ")
    if header.upper() != expected_header or not payload:
        raise SCPIError(f"Unexpected reply to {expected_header}?: {response!r}")
    return [part.strip().upper() for part in payload.split(",")]


class SDG1022XDriver:
    """Configure basic TCP or USBTMC outputs with independent channels and exclusive control.

    The driver owns a single SCPI session. It caches verified requests per channel and
    tracks possible live outputs separately so close can retry an unconfirmed shutdown.
    """

    def __init__(
        self, host: str | None = None, *, usb_resource: str | None = None,
        port: int = 5025, timeout: float = 5.0,
        socket_factory: Callable[..., socket.socket] = socket.create_connection,
    ) -> None:
        """Select a transport and initialize the channel safety state.

        Invalid timeout, target selection or USB resource syntax raises ValueError.

        Args:
            host: TCP hostname or IP address, omitted for USB.
            usb_resource: USB VISA INSTR name, omitted for TCP.
            port: TCP port for SCPI commands.
            timeout: I/O timeout in seconds.
            socket_factory: Callable opening a TCP socket from an address and timeout.
        """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        self._scpi = _make_connection(host, port, timeout, socket_factory, usb_resource)
        self._lock = Lock()  # Keep verification and enable commands together.
        self._configured: dict[str, WaveformSettings] = {}  # Verified requests by channel.
        self._possibly_enabled: set[str] = set()  # Outputs awaiting confirmed OFF.

    def connect(self) -> None:
        """Connect without changing either channel.

        Connection failures raise SCPIError.
        """
        with self._lock:
            self._scpi.connect()

    def close(self) -> None:
        """Disable outputs enabled through this driver, then close the connection.

        Unsuccessful cleanup raises SCPIError.
        """
        with self._lock:
            try:
                failures = []
                # Try every outstanding channel even if one shutdown cannot be confirmed.
                for source in sorted(self._possibly_enabled):
                    try:
                        self._disable(source)
                    except SCPIError as exc:
                        failures.append(f"{source}: {exc}")
                if failures:
                    raise SCPIError("Could not confirm output off for " + "; ".join(failures))
            finally:
                # A later connection must verify its own settings before enabling output.
                self._configured.clear()
                self._scpi.close()

    def __enter__(self) -> "SDG1022XDriver":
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
        try:
            self.close()
        except SCPIError:
            if exc_type is None:
                raise
            logger.exception("Could not cleanly close SDG1022X session")

    def identify(self) -> str:
        """Return the raw manufacturer, model, serial number, and firmware response.

        An unsuccessful identity query raises SCPIError.
        """
        with self._lock:
            return self._scpi.query("*IDN?")

    def _output_state(self, source: str) -> tuple[str, dict[str, str]]:
        """Query the generator's current output state and load options.

        Return the ON/OFF state and option dictionary. Malformed replies raise SCPIError.

        Args:
            source: SCPI output identifier C1 or C2.
        """
        fields = _reply_fields(self._scpi.query(f"{source}:OUTP?"), f"{source}:OUTP")
        # The first field is the switch state. Remaining fields are name/value pairs.
        state, *options = fields
        if state not in {"ON", "OFF"} or len(options) % 2:
            raise SCPIError(f"Invalid {source} output state")
        return state, dict(zip(options[::2], options[1::2]))

    def _disable(self, source: str) -> None:
        """Request shutdown and retain the channel for cleanup until OFF is confirmed.

        An unconfirmed shutdown raises SCPIError.

        Args:
            source: SCPI output identifier C1 or C2.
        """
        self._scpi.write(f"{source}:OUTP OFF")
        if self._output_state(source)[0] != "OFF":
            raise SCPIError(f"{source} still reports output enabled")
        # Clear the shutdown obligation only after OFF has been read back.
        self._possibly_enabled.discard(source)

    def configure_waveform(
        self, channel: int, *, waveform: str, frequency_hz: float, amplitude_vpp: float,
        offset_v: float = 0.0, phase_deg: float = 0.0,
    ) -> WaveformSettings:
        """Disable the output, configure a basic waveform for Hi-Z, and verify readback.

        Return verified WaveformSettings. Invalid arguments raise ValueError.
        Communication and readback failures raise SCPIError.

        Args:
            channel: Generator output 1 or 2.
            waveform: Basic waveform name, SINE, SQUARE or RAMP.
            frequency_hz: Requested repetition rate in hertz.
            amplitude_vpp: Peak-to-peak amplitude in volts for a high-impedance load.
            offset_v: DC offset in volts.
            phase_deg: Initial phase in degrees from 0 through 360.
        """
        source = _channel(channel)
        settings = WaveformSettings(
            waveform.upper(), frequency_hz, amplitude_vpp, offset_v, phase_deg
        )
        # Reject invalid settings before changing the current output.
        _validate(settings)
        with self._lock:
            # Invalidate the old request before any command can leave a partial setup.
            self._configured.pop(source, None)
            self._disable(source)
            # Disable modulation, sweep and burst modes that could alter the basic waveform.
            for command in ("MDWV", "SWWV", "BTWV"):
                self._scpi.write(f"{source}:{command} STATE,OFF")
            self._scpi.write(f"{source}:CMBN OFF")
            self._scpi.write(f"{source}:HARM HARMSTATE,OFF")
            self._scpi.write(f"{source}:OUTP LOAD,HZ")
            self._scpi.write(f"{source}:OUTP PLRT,NOR")
            # Program the shape before applying its numeric parameters.
            for key, value in (
                ("WVTP", settings.waveform), ("FRQ", f"{frequency_hz:.12g}"),
                ("AMP", f"{amplitude_vpp:.12g}"), ("OFST", f"{offset_v:.12g}"),
                ("PHSE", f"{phase_deg:.12g}"),
            ):
                self._scpi.write(f"{source}:BSWV {key},{value}")
            # Cache only requests that pass instrument readback.
            actual = self._verify_settings(source, settings)
            self._configured[source] = settings
            return actual

    def _verify_settings(self, source: str, requested: WaveformSettings) -> WaveformSettings:
        """Verify the disabled channel's load, polarity and waveform parameters.

        Return the parsed WaveformSettings. Inconsistent readback raises SCPIError.

        Args:
            source: SCPI output identifier C1 or C2.
            requested: Previously requested waveform settings for comparison.
        """
        # Check load and polarity before interpreting the amplitude and offset.
        state, options = self._output_state(source)
        if state != "OFF" or options.get("LOAD") != "HZ" or options.get("PLRT") != "NOR":
            raise SCPIError(f"{source} must report output off, Hi-Z load, and normal polarity")
        fields = _reply_fields(self._scpi.query(f"{source}:BSWV?"), f"{source}:BSWV")
        if len(fields) % 2:
            raise SCPIError(f"Invalid {source} waveform readback")
        # Pair alternating keys and values before stripping unit suffixes.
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

        # Use the shortest angular difference so 0 and 360 degrees compare equally.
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
        """Enable an output only after rechecking its basic waveform and load.

        Invalid channels raise ValueError. Missing configuration or failed confirmation
        raises SCPIError.

        Args:
            channel: Generator output 1 or 2.
        """
        source = _channel(channel)
        with self._lock:
            if source in self._possibly_enabled:
                self._disable(source)
            if source not in self._configured:
                raise SCPIError(f"Configure {source} before enabling output")
            self._verify_settings(source, self._configured[source])
            # Track the channel before ON because the acknowledgment can be lost.
            self._possibly_enabled.add(source)
            try:
                self._scpi.write(f"{source}:OUTP ON")
                if self._output_state(source)[0] != "ON":
                    raise SCPIError(f"{source} did not confirm output enabled")
            except BaseException:
                # Attempt shutdown even on interruption and preserve the original failure.
                try:
                    self._disable(source)
                except SCPIError:
                    logger.exception("Could not confirm %s output off after enable failed", source)
                raise

    def disable_output(self, channel: int) -> None:
        """Turn off a channel and confirm the reported output state.

        Invalid channels raise ValueError. Unconfirmed shutdown raises SCPIError.

        Args:
            channel: Generator output 1 or 2.
        """
        with self._lock:
            self._disable(_channel(channel))

    def output_enabled(self, channel: int) -> bool:
        """Read the instrument's current output state for the channel.

        Return True for ON. Invalid channels raise ValueError and malformed replies raise
        SCPIError.

        Args:
            channel: Generator output 1 or 2.
        """
        with self._lock:
            return self._output_state(_channel(channel))[0] == "ON"
