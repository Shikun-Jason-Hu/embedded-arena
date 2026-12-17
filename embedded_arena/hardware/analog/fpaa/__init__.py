# File: __init__.py
# Purpose: Expose the PiKa driver, status types and configuration errors.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

"""Primary AHF programming for the Okika PiKa FPAA HAT.

Exposes the core public API for parsing Anadigm `.ahf` configuration bitstreams,
driving the Raspberry Pi SPI/GPIO configuration interface on the PiKa HAT,
and handling hardware or bitstream validation errors.
"""

# AHF ASCII hex bitstream parser and framing validator.
from .ahf import read_ahf

# Structured exception hierarchy for AHF parsing, SSH/transport, and PiKa hardware faults.
from .exceptions import AHFError, FPAAError, PiKaConnectionError, PiKaHardwareError

# Local Raspberry Pi SPI/GPIO controller and hardware status pin snapshot dataclass.
from .pika import PiKaDriver, PiKaStatus

# Explicit public package exports for `from embedded_arena.hardware.analog.fpaa import *`.
__all__ = [
    "AHFError",
    "FPAAError",
    "PiKaConnectionError",
    "PiKaDriver",
    "PiKaHardwareError",
    "PiKaStatus",
    "read_ahf",
]