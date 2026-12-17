# File: exceptions.py
# Purpose: Distinguish malformed configurations from board and connection failures.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# Date: 12/8/26
# Author: Aaron Wong
"""Errors raised by the FPAA programming driver.

Defines the structured exception hierarchy used across local Raspberry Pi SPI/GPIO
operations (`PiKaDriver`), SSH remote control (`RemotePiKaController`), and AHF
bitstream validation (`read_ahf`). Catching `FPAAError` handles any fault in the
FPAA programming subsystem, while subclasses distinguish bitstream errors from
hardware or transport failures.
"""


class FPAAError(Exception):
    """Base error for FPAA driver operations.

    All custom exceptions raised during AHF parsing, remote transport, and
    PiKa HAT configuration inherit from this root exception class.
    """


class AHFError(FPAAError):
    """An AHF file could not be read or failed validation.

    Raised by `read_ahf()` when the source file cannot be opened, contains
    non-hexadecimal lines, lacks the AN231E04 synchronization header, or has an
    incomplete configuration payload.
    """


class PiKaHardwareError(FPAAError):
    """A hardware operation failed or the board asserted ERR_B.

    Raised when GPIO/SPI initialization fails, configuration clocking times
    out, or the AN231E04 FPAA reports a configuration error (`err_b == False`)
    or fails to assert `ACTIVATE` after bitstream transfer.
    """


# Subclass of PiKaHardwareError so callers catching hardware faults also catch link drops.
class PiKaConnectionError(PiKaHardwareError):
    """A connection could not be established or is required.

    Raised when an operation is attempted on a closed/unconnected driver or
    when the SSH/stdio session to the Raspberry Pi host fails to connect or
    terminates unexpectedly.
    """