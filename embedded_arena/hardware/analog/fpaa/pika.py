"""Program an Okika PiKa FPAA HAT using primary AHF configuration files."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .ahf import read_ahf
from .exceptions import AHFError, PiKaHardwareError
from .transport import MAX_TRANSFER_BYTES, _PiKaTransport


@dataclass(frozen=True)
class PiKaStatus:
    """Raw BCM input levels. True means high, including for active-low pins."""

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
        if chip_select_mode not in ("native", "remapped"):
            raise ValueError("chip_select_mode must be 'native' or 'remapped'")
        self._transport = _PiKaTransport(
            spi_factory, gpio, sleep, disable_spi_cs=chip_select_mode == "native"
        )

    def connect(self) -> None:
        """Open SPI and claim GPIO with reset asserted. Repeated calls are safe."""
        self._transport.open()

    def reset(self) -> None:
        """Reset the connected board, enable its local clock, and check readiness."""
        self._transport.reset()
        self._transport.transfer(b"\x00")
        if not self.get_status().err_b:
            raise PiKaHardwareError("PiKa ERR_B stayed low after reset; check ACLK and wiring")

    def load_configuration(self, path: str | Path) -> PiKaStatus:
        """Validate an AHF file, reset the board, send the payload, and read status.

        Raise AHFError before hardware access if the file fails validation.
        Raise PiKaHardwareError if communication fails or status pins indicate failure.
        """
        payload = read_ahf(path)
        if len(payload) > MAX_TRANSFER_BYTES:
            raise AHFError(f"{path}: exceeds the {MAX_TRANSFER_BYTES}-byte SPI transfer limit")
        self.reset()
        self._transport.transfer(payload)
        status = self.get_status()
        if not status.err_b:
            raise PiKaHardwareError("PiKa asserted ERR_B after the configuration transfer")
        if not status.cfgflg_b or not status.activate:
            raise PiKaHardwareError(
                f"PiKa failed to activate configuration "
                f"(cfgflg_b={status.cfgflg_b}, activate={status.activate}, err_b={status.err_b})"
            )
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
        if exc_type is None:
            self.close()
        else:
            self._transport.close_after_failure()
