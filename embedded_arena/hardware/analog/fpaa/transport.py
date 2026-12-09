"""Local Raspberry Pi SPI and GPIO access for the PiKa."""

import importlib
import logging
from collections.abc import Callable

from .exceptions import PiKaConnectionError, PiKaHardwareError

RESET_B = 26
CFGFLG_B = 23
ACTIVATE = 24
ERR_B = 25
CE0 = 8
LOCAL_ACLK_EN = 14
ACLK_SEL0 = 5
ACLK_SEL1 = 6
_STATUS_PINS = (CFGFLG_B, ACTIVATE, ERR_B)
_RESERVED_INPUTS = (16, 17, 18, 19, 20, 21, 12, 13)

# Keep the complete primary payload in one xfer2 call, as in spitest.py.
MAX_TRANSFER_BYTES = 4096

logger = logging.getLogger(__name__)


class _PiKaTransport:
    def __init__(
        self,
        spi_factory: Callable[[], object] | None,
        gpio: object | None,
        sleep: Callable[[float], None],
        *,
        disable_spi_cs: bool,
    ) -> None:
        self._spi_factory = spi_factory
        self._gpio = gpio
        self._sleep = sleep
        self._disable_spi_cs = disable_spi_cs
        self._spi = None
        self._pins: list[int] = []
        self.connected = False

    def open(self) -> None:
        if self.connected:
            return

        try:
            if self._gpio is None:
                self._gpio = importlib.import_module("RPi.GPIO")
            factory = self._spi_factory
            if factory is None:
                factory = importlib.import_module("spidev").SpiDev

            self._gpio.setmode(self._gpio.BCM)
            self._setup(RESET_B, self._gpio.OUT, initial=self._gpio.LOW)
            for pin in _STATUS_PINS:
                self._setup(pin, self._gpio.IN)
            if self._disable_spi_cs:
                # Idle high (deasserted) when manually controlling CE0 via GPIO.
                self._setup(CE0, self._gpio.OUT, initial=self._gpio.HIGH)
            for pin in (LOCAL_ACLK_EN, ACLK_SEL0, ACLK_SEL1):
                self._setup(pin, self._gpio.OUT, initial=self._gpio.LOW)
            for pin in _RESERVED_INPUTS:
                self._setup(pin, self._gpio.IN)

            self._spi = factory()
            self._spi.open(0, 0)
            self._spi.mode = 0
            if self._disable_spi_cs:
                self._spi.no_cs = True
            self._spi.lsbfirst = False
            self._spi.bits_per_word = 8
            self._spi.max_speed_hz = 32_000_000
            self.connected = True
        except BaseException as exc:
            self.close_after_failure()
            if isinstance(exc, Exception):
                raise PiKaConnectionError(f"Could not connect to PiKa: {exc}") from exc
            raise

    def _setup(self, pin: int, direction: int, **kwargs: int) -> None:
        # Include the current pin in cleanup in case setup fails after claiming it.
        self._pins.append(pin)
        self._gpio.setup(pin, direction, **kwargs)

    def reset(self) -> None:
        self._require_connection()
        try:
            self._gpio.output(RESET_B, self._gpio.LOW)
            self._gpio.output(LOCAL_ACLK_EN, self._gpio.HIGH)
            self._gpio.output(ACLK_SEL0, self._gpio.LOW)
            self._gpio.output(ACLK_SEL1, self._gpio.LOW)
            if self._disable_spi_cs:
                self._gpio.output(CE0, self._gpio.HIGH)
            self._sleep(0.02)
            self._gpio.output(RESET_B, self._gpio.HIGH)
            self._sleep(0.1)
        except Exception as exc:
            raise PiKaHardwareError(f"PiKa reset failed: {exc}") from exc

    def transfer(self, payload: bytes) -> None:
        self._require_connection()
        try:
            if self._disable_spi_cs:
                self._gpio.output(CE0, self._gpio.LOW)
            try:
                received = self._spi.xfer2(list(payload))
            finally:
                if self._disable_spi_cs:
                    self._gpio.output(CE0, self._gpio.HIGH)
            if len(received) != len(payload):
                raise OSError(f"expected {len(payload)} SPI bytes, received {len(received)}")
        except Exception as exc:
            raise PiKaHardwareError(f"PiKa SPI transfer failed: {exc}") from exc

    def status(self) -> tuple[bool, bool, bool]:
        self._require_connection()
        try:
            cfgflg_b, activate, err_b = (bool(self._gpio.input(pin)) for pin in _STATUS_PINS)
            return cfgflg_b, activate, err_b
        except Exception as exc:
            raise PiKaHardwareError(f"Could not read PiKa status pins: {exc}") from exc

    def _require_connection(self) -> None:
        if not self.connected:
            raise PiKaConnectionError("Call connect() before accessing the PiKa")

    def close(self) -> None:
        self.connected = False
        spi, self._spi = self._spi, None
        pins, self._pins = self._pins, []
        spi_error: Exception | None = None
        if spi is not None:
            try:
                spi.close()
            except Exception as exc:
                spi_error = PiKaHardwareError(f"Could not close PiKa SPI: {exc}")

        if pins:
            try:
                self._gpio.cleanup(pins)
            except Exception as exc:
                if spi_error is not None:
                    logger.exception("PiKa GPIO cleanup also failed after SPI close error")
                    raise spi_error
                raise PiKaHardwareError(f"Could not release PiKa GPIO: {exc}") from exc

        if spi_error is not None:
            raise spi_error

    def close_after_failure(self) -> None:
        """Attempt cleanup while preserving the original error."""
        try:
            self.close()
        except Exception:
            logger.exception("PiKa cleanup failed")
