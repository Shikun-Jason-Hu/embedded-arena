# File: ahf.py
# Purpose: Decode primary AHF text before the SPI transfer.
# FPAA documentation only
# Author: Shikun Jason Hu
# Date: December 16, 2026

# 12/8/26
# Author: Aaron Wong
"""Read the ASCII primary configuration exports used by the Okika PiKa.

AnadigmDesigner2 exports `.ahf` primary configuration files as plain ASCII text
with one two-digit hexadecimal byte per line. This module parses those hex
lines into raw binary payloads and validates the synchronization header,
AN231E04 device identifier, and minimum payload length before SPI transfer.
"""

import re
from pathlib import Path

from .exceptions import AHFError

# Expected 10-byte primary bitstream header: leading preamble bytes, Anadigm
# synchronization word (0xD5, 0xB7), and AN231E04 primary device identifier.
_PRIMARY_PREFIX = bytes.fromhex("00 00 00 00 00 D5 B7 20 01 00")

# Matches an exact two-digit ASCII hexadecimal byte (case-insensitive) per line.
_HEX_BYTE = re.compile(rb"[0-9a-fA-F]{2}")


def read_ahf(path: str | Path) -> bytes:
    """Read and validate a PiKa primary AHF file, returning its exact payload.

    Accept LF or CRLF with one two-digit ASCII hex byte per line. Verify the
    synchronization bytes and AN231E04 device ID and require a header and body.
    Raise AHFError for unreadable files or invalid input.
    """
    # Read the raw ASCII file bytes from disk, wrapping OS errors in AHFError.
    try:
        source = Path(path).read_bytes()
    except OSError as exc:
        raise AHFError(f"Could not read AHF file {path}: {exc}") from exc

    return _decode_ahf(source, path)


def _decode_ahf(source: bytes, path: str | Path) -> bytes:
    """Parse ASCII hex lines into bytes and verify AN231E04 primary AHF framing.

    Args:
        source: Raw file contents read from `path`.
        path: Source file path used to format line-numbered error diagnostics.

    Returns:
        Validated binary configuration stream ready for SPI clocking.

    Raises:
        AHFError: If any line is not two hex digits, the sync/device prefix is
            missing, or the configuration body is truncated.
    """
    payload = bytearray()

    # Decode each LF- or CRLF-delimited line into a single byte (1-based line numbers).
    for number, line in enumerate(source.splitlines(), start=1):
        if _HEX_BYTE.fullmatch(line) is None:
            raise AHFError(f"{path}:{number}: expected exactly two hex digits")
        payload.append(int(line, 16))

    # Confirm the bitstream starts with the expected sync sequence and AN231E04 ID.
    if not payload.startswith(_PRIMARY_PREFIX):
        raise AHFError(f"{path}: missing PiKa synchronization bytes or AN231E04 device ID")

    # Require configuration body data and trailing framing bytes beyond the 10-byte prefix.
    if len(payload) <= len(_PRIMARY_PREFIX) + 2:
        raise AHFError(f"{path}: incomplete primary configuration")

    return bytes(payload)