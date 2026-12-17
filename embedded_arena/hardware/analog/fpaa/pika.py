# File: pika.py
# Purpose: Manage board reset, configuration and status through the Pi transport.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# 12/7/26
# Author: Aaron Wong
"""Program an Okika PiKa FPAA HAT using primary AHF configuration files.

Provides the local Raspberry Pi hardware driver (`PiKaDriver`) and GPIO status
snapshot (`PiKaStatus`) for resetting the Okika PiKa quad-FPAA HAT, clocking
AN231E04 primary `.ahf` configuration bitstreams over SPI0, and verifying the
board's configuration and error status pins (`CFGFLG_B`, `ACTIVATE`, `ERR_B`).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# AHF ASCII-to-binary parser, exception types, and low-level Raspberry Pi SPI/GPIO transport.
from .ahf import read_ahf
from .exceptions import AHFError, PiKaHardwareError
from .transport import MAX_TRANSFER_BYTES, _PiKaTransport


@dataclass(frozen=True)
class PiKaStatus:
    """Raw BCM input levels sampled from the PiKa HAT status pins.

    All fields reflect raw logic levels where `True` means logic high (3.3 V):
      - `cfgflg_b`: Active-low configuration flag (high when ready/idle).
      - `activate`: High once the AN231E04 device(s) have shifted the full
        configuration bitstream and entered active analog operation.
      - `err_b`: Active-low error indicator (high during normal operation; low
        signals a synchronization, framing, or clock error).
    """

    cfgflg_b: bool
    activate: bool
    err_b: bool


class PiKaDriver:
    """Program a single PiKa HAT under exclusive, serialized GPIO/SPI access.

    Supply a spidev-compatible factory, an RPi.GPIO-compatible object, and/or
    a replacement for time.sleep for tests. Default modules load at connect().
    Use chip_select_mode="remapped" when Linux routes SPI0 CS0 to unused BCM 7.
    """

    def __init__(
        self,
        *,
        chip_select_mode: Literal["native", "remapped"] = "native",
        spi_factory: Callable[[], object] | None = None,
        gpio: object | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Configure the PiKa SPI/GPIO transport without opening hardware yet.

        Args:
            chip_select_mode: `"native"` disables hardware SPI CS so GPIO CS is
                driven manually; `"remapped"` lets SPI0 toggle unused BCM 7.
            spi_factory: Optional `spidev`-compatible constructor for unit tests.
            gpio: Optional `RPi.GPIO`-compatible module/mock for unit tests.
            sleep: Delay function used for reset and clocking timing pulses.
        """
        if chip_select_mode not in ("native", "remapped"):
            raise ValueError("chip_select_mode must be 'native' or 'remapped'")
        # Native mode sets `no_cs` on spidev so PiKa chip-select timing is controlled via GPIO.
        self._transport = _PiKaTransport(
            spi_factory, gpio, sleep, disable_spi_cs=chip_select_mode == "native"
        )

    def connect(self) -> None:
        """Open SPI and claim GPIO with reset asserted. Repeated calls are safe."""
        self._transport.open()

    def reset(self) -> None:
        """Reset the connected board, enable its local clock, and check readiness."""
        # Pulse hardware reset, then send a 1-byte dummy clock burst to wake ACLK.
        self._transport.reset()
        self._transport.transfer(b"\x00")
        # ERR_B is active-low; if it remains low after reset, ACLK or board power/wiring is faulted.
        if not self.get_status().err_b:
            raise PiKaHardwareError("PiKa ERR_B stayed low after reset; check ACLK and wiring")

    def load_configuration(self, path: str | Path) -> PiKaStatus:
        """Validate an AHF file, reset the board, send the payload, and read status.

        Raise AHFError before hardware access if the file fails validation.
        Raise PiKaHardwareError if communication fails or ERR_B is sampled low.
        """
        # 1. Decode and validate the ASCII AHF file in memory before touching hardware.
        payload = read_ahf(path)
        if len(payload) > MAX_TRANSFER_BYTES:
            raise AHFError(f"{path}: exceeds the {MAX_TRANSFER_BYTES}-byte SPI transfer limit")

        # 2. Reset the FPAA chain, stream the configuration bitstream over SPI, and check ERR_B.
        self.reset()
        self._transport.transfer(payload)
        # The driver checks ERR_B here. The benchmark also checks activation and CFGFLG_B.
        status = self.get_status()
        if not status.err_b:
            raise PiKaHardwareError("PiKa asserted ERR_B after the configuration transfer")
        return status

    def get_status(self) -> PiKaStatus:
        """Sample CFGFLG_B, ACTIVATE, and ERR_B on the connected board."""
        return PiKaStatus(*self._transport.status())

    def close(self) -> None:
        """Close SPI and release the GPIO pins claimed by this driver."""
        self._transport.close()

    def __enter__(self) -> "PiKaDriver":
        """Connect and return this driver."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        """Release resources and preserve any exception from the context body."""
        # On normal exit, perform full teardown; on error, run failure-safe GPIO/SPI cleanup.
        if exc_type is None:
            self.close()
        else:
            self._transport.close_after_failure()