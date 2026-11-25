"""The public id of a dataset (CO-5, D6): a ULID, for /records/<public_id>/.

A dataset keeps its sequential id, which version 2.12's addresses, mails and
records carry (D6), and gets an id of its own for the addresses that are
new: 26 characters of Crockford's base 32, the milliseconds of its creation
in the first 48 bits and 80 random ones after them. It sorts by when the
dataset was made, names neither the dataset nor its owner, and cannot be
guessed from another one, so nobody walks the drafts by counting (A15-03).
Crockford's alphabet has no I, L, O or U, so an id read aloud or copied by
hand is not mistaken for another, and an id written in small letters is the
same id.
"""

import re
import secrets
from datetime import datetime, timezone

#: Crockford's base 32.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LENGTH = 26
#: A ULID, in either case: its first character holds 3 bits of the time.
PUBLIC_ID = re.compile(r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$", re.IGNORECASE)


def _milliseconds(when) -> int:
    if when is None:
        when = datetime.now(timezone.utc)
    if when.tzinfo is None:
        # Every DateTime column here holds naive UTC.
        when = when.replace(tzinfo=timezone.utc)
    return int(when.timestamp() * 1000)


def encode(value: int) -> str:
    """A 128-bit number as the 26 characters of a ULID."""
    return "".join(ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


def new_public_id(when=None, randomness: int | None = None) -> str:
    """A ULID for a dataset made at ``when`` (now by default), its 80 random
    bits from ``randomness`` when given (a migration that must mint the same
    id every run) and from the system's generator otherwise."""
    if randomness is None:
        randomness = secrets.randbits(80)
    value = (_milliseconds(when) & (2**48 - 1)) << 80 | (randomness & (2**80 - 1))
    return encode(value)


def normalized(text) -> str | None:
    """``text`` as the public id it names, in capitals, or None when it
    cannot be one."""
    if not isinstance(text, str) or not PUBLIC_ID.match(text.strip()):
        return None
    return text.strip().upper()
