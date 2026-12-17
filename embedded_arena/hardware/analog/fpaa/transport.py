# File: transport.py
# Purpose: Own local GPIO lines and SPI transfers for the PiKa driver.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# 12/7/26
# Author: Aaron Wong
"""Local Raspberry Pi SPI and GPIO access for the PiKa.

Encapsulates low-level BCM GPIO pin setup, hardware reset and analog master
clock (ACLK) selection, single-burst SPI0 configuration transfers (`xfer2`),
status pin sampling, and safe resource cleanup for the Okika PiKa FPAA HAT.
"""

import importlib
import logging
from collections.abc import Callable

from .exceptions import PiKaConnectionError, PiKaHardwareError

# BCM GPIO pin assignments for the Okika PiKa FPAA HAT interface.
RESET_B = 26        # Active-low hardware reset to the AN231E04 FPAA chain
CFGFLG_B = 23       # Active-low configuration flag output from the FPAA
ACTIVATE = 24       # Asserted high when the FPAA chain enters active analog mode
ERR_B = 25          # Active-low configuration/synchronization error indicator
CE0 = 8             # SPI0 chip-enable 0 (driven low manually in native CS mode)
LOCAL_ACLK_EN = 14  # Enables the PiKa HAT's local analog clock (ACLK) generator
ACLK_SEL0 = 5       # Analog master clock frequency-select bit 0
ACLK_SEL1 = 6       # Analog master clock frequency-select bit 1

# Ordered tuple of hardware status input pins sampled by PiKaStatus.
_STATUS_PINS = (CFGFLG_B, ACTIVATE, ERR_B)

# Additional HAT-connected BCM pins configured as high-impedance inputs to prevent contention.
_RESERVED_INPUTS = (16, 17, 18, 19, 20, 21, 12, 13)

# Keep the complete primary payload in one xfer2 call, as in spitest.py.
MAX_TRANSFER_BYTES = 4096

logger = logging.getLogger(__name__)


class _PiKaTransport:
    """Low-level SPI0 and BCM GPIO transport backing `PiKaDriver`."""

    def __init__(
        self,
        spi_factory: Callable[[], object] | None,
        gpio: object | None,
        sleep: Callable[[float], None],
        *,
        disable_spi_cs: bool,
    ) -> None:
        """Store hardware factories, timing helper, and chip-select mode."""
        self._spi_factory = spi_factory
        self._gpio = gpio
        self._sleep = sleep
        self._disable_spi_cs = disable_spi_cs
        self._spi = None  # SPI handle acquired lazily on the Pi.
        self._pins: list[int] = []  # BCM lines tracked for partial setup cleanup.
        self.connected = False

    def open(self) -> None:
        """Claim BCM GPIO pins and open SPI0 (`/dev/spidev0.0`) at 32 MHz Mode 0.

        Initializes `RESET_B` low so the FPAA chain stays held in reset until an
        explicit `reset()` sequence enables ACLK and releases reset. Rolls back
        any partially claimed GPIO/SPI resources on error.
        """
        if self.connected:
            return

        try:
            # Lazily import RPi.GPIO and spidev on the Raspberry Pi unless injected by tests.
            if self._gpio is None:
                self._gpio = importlib.import_module("RPi.GPIO")
            factory = self._spi_factory
            if factory is None:
                factory = importlib.import_module("spidev").SpiDev

            # Configure BCM numbering, hold RESET_B low, and register status/control/reserved pins.
            self._gpio.setmode(self._gpio.BCM)
            self._setup(RESET_B, self._gpio.OUT, initial=self._gpio.LOW)
            for pin in _STATUS_PINS:
                self._setup(pin, self._gpio.IN)
            for pin in (CE0, LOCAL_ACLK_EN, ACLK_SEL0, ACLK_SEL1):
                self._setup(pin, self._gpio.OUT, initial=self._gpio.LOW)
            for pin in _RESERVED_INPUTS:
                self._setup(pin, self._gpio.IN)

            # Open SPI0 bus 0, device 0 in Mode 0 (CPOL=0, CPHA=0), MSB-first at 32 MHz.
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
        """Register `pin` for cleanup and configure its BCM direction/initial state."""
        # Include the current pin in cleanup in case setup fails after claiming it.
        self._pins.append(pin)
        self._gpio.setup(pin, direction, **kwargs)

    def reset(self) -> None:
        """Assert `RESET_B`, enable local ACLK (`ACLK_SEL=00`), and release reset."""
        self._require_connection()
        try:
            # Assert active-low reset, enable the onboard clock oscillator, and assert CE0 low.
            self._gpio.output(RESET_B, self._gpio.LOW)
            self._gpio.output(LOCAL_ACLK_EN, self._gpio.HIGH)
            self._gpio.output(ACLK_SEL0, self._gpio.LOW)
            self._gpio.output(ACLK_SEL1, self._gpio.LOW)
            self._gpio.output(CE0, self._gpio.LOW)
            self._sleep(0.02)  # Hold reset low for 20 ms while ACLK stabilizes.

            # Release reset and wait 100 ms for the AN231E04 chain to initialize.
            self._gpio.output(RESET_B, self._gpio.HIGH)
            self._sleep(0.1)
        except Exception as exc:
            raise PiKaHardwareError(f"PiKa reset failed: {exc}") from exc

    def transfer(self, payload: bytes) -> None:
        """Clock `payload` bytes into the FPAA configuration port in one SPI burst."""
        self._require_connection()
        try:
            received = self._spi.xfer2(list(payload))
            if len(received) != len(payload):
                raise OSError(f"expected {len(payload)} SPI bytes, received {len(received)}")
        except Exception as exc:
            raise PiKaHardwareError(f"PiKa SPI transfer failed: {exc}") from exc

    def status(self) -> tuple[bool, bool, bool]:
        """Read raw boolean logic levels for `(CFGFLG_B, ACTIVATE, ERR_B)`."""
        self._require_connection()
        try:
            cfgflg_b, activate, err_b = (bool(self._gpio.input(pin)) for pin in _STATUS_PINS)
            return cfgflg_b, activate, err_b
        except Exception as exc:
            raise PiKaHardwareError(f"Could not read PiKa status pins: {exc}") from exc

    def _require_connection(self) -> None:
        """Raise `PiKaConnectionError` if `open()` has not been called."""
        if not self.connected:
            raise PiKaConnectionError("Call connect() before accessing the PiKa")

    def close(self) -> None:
        """Close the SPI device and release all claimed BCM GPIO pins."""
        self.connected = False
        spi, self._spi = self._spi, None
        pins, self._pins = self._pins, []
        try:
            if spi is not None:
                spi.close()
        except Exception as exc:
            raise PiKaHardwareError(f"Could not close PiKa SPI: {exc}") from exc
        finally:
            if pins:
                try:
                    self._gpio.cleanup(pins)
                except Exception as exc:
                    raise PiKaHardwareError(f"Could not release PiKa GPIO: {exc}") from exc

    def close_after_failure(self) -> None:
        """Attempt cleanup while preserving the original error."""
        try:
            self.close()
        except Exception:
            logger.exception("PiKa cleanup failed")