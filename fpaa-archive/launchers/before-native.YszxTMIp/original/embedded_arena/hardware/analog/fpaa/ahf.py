"""Read the ASCII primary configuration exports used by the Okika PiKa."""

import re
from pathlib import Path

from .exceptions import AHFError

_PRIMARY_PREFIX = bytes.fromhex("00 00 00 00 00 D5 B7 20 01 00")
_HEX_BYTE = re.compile(rb"[0-9a-fA-F]{2}")


def read_ahf(path: str | Path) -> bytes:
    """Read and validate a PiKa primary AHF file, returning its exact payload.

    Accept LF or CRLF with one two-digit ASCII hex byte per line. Verify the
    synchronization bytes and AN231E04 device ID and require a header and body.
    Raise AHFError for unreadable files or invalid input.
    """
    try:
        source = Path(path).read_bytes()
    except OSError as exc:
        raise AHFError(f"Could not read AHF file {path}: {exc}") from exc

    return _decode_ahf(source, path)


def _decode_ahf(source: bytes, path: str | Path) -> bytes:
    payload = bytearray()
    for number, line in enumerate(source.splitlines(), start=1):
        if _HEX_BYTE.fullmatch(line) is None:
            raise AHFError(f"{path}:{number}: expected exactly two hex digits")
        payload.append(int(line, 16))

    if not payload.startswith(_PRIMARY_PREFIX):
        raise AHFError(f"{path}: missing PiKa synchronization bytes or AN231E04 device ID")
    if len(payload) <= len(_PRIMARY_PREFIX) + 2:
        raise AHFError(f"{path}: incomplete primary configuration")
    return bytes(payload)
