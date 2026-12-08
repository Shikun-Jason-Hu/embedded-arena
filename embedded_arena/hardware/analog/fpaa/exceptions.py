"""Errors raised by the FPAA programming driver."""


class FPAAError(Exception):
    """Base error for FPAA driver operations."""


class AHFError(FPAAError):
    """An AHF file could not be read or failed validation."""


class PiKaHardwareError(FPAAError):
    """A hardware operation failed or the board asserted ERR_B."""


class PiKaConnectionError(PiKaHardwareError):
    """A connection could not be established or is required."""
