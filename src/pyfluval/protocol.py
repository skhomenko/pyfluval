"""Encode and decode Plant 4.0 messages. This module has no Bluetooth code."""

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

STATUS_REQUEST = b"\xd0\xff"
SET_PRO = b"\xd1\xa1\x01\x02"

_CLOCK_HEADER = 0xCD
_FIRST_YEAR = 2000  # The clock command sends the year as one byte, counted from this year.
_STATUS_HEADER = 0xD2
_MODE_KEY = 1

# CBOR major types, and the two simple values that the light uses
_UNSIGNED = 0
_BYTES = 2
_MAP = 5
_SIMPLE = 7
_FALSE = 20
_TRUE = 21

type Value = int | bool | bytes


class ProtocolError(ValueError):
    """The data does not fit the protocol that pyfluval knows."""


class IncompleteMessageError(ProtocolError):
    """The message is valid so far, but more data is needed."""


class Mode(IntEnum):
    """Operating mode of the light."""

    MANUAL = 0
    AUTO = 1
    PRO = 2


def mode_name(mode: Mode | int) -> str:
    """Return the name of a mode, also for a value that is not in ``Mode``."""
    return mode.name if isinstance(mode, Mode) else f"unknown ({mode})"


@dataclass(frozen=True)
class Status:
    """Status of the light."""

    mode: Mode | int
    """A plain ``int`` if the light sends a value that is not in ``Mode``."""

    values: dict[int, Value]
    """All values by key. Only the meaning of the mode key is verified."""


class _Reader:
    """Read the CBOR types that the light uses: integers, booleans, byte strings and a map."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._position = 0

    @property
    def at_end(self) -> bool:
        return self._position == len(self._data)

    def take(self, length: int) -> bytes:
        end = self._position + length
        if end > len(self._data):
            raise IncompleteMessageError("The message is incomplete")
        part = self._data[self._position : end]
        self._position = end
        return part

    def head(self) -> tuple[int, int]:
        """Return the major type and the argument: a value, a length or a number of pairs."""
        initial = self.take(1)[0]
        major, argument = initial >> 5, initial & 0x1F
        if argument < 24:
            return major, argument
        if argument < 28 and major != _SIMPLE:
            return major, int.from_bytes(self.take(1 << (argument - 24)))
        raise ProtocolError(f"Unsupported CBOR item 0x{initial:02X}")

    def value(self) -> Value:
        major, argument = self.head()
        if major == _UNSIGNED:
            return argument
        if major == _BYTES:
            return self.take(argument)
        if major == _SIMPLE and argument in (_FALSE, _TRUE):
            return argument == _TRUE
        raise ProtocolError(f"Unsupported CBOR type {major}")


def encode_clock(time: datetime) -> bytes:
    """Encode the command that sets the clock of the light.

    The command has no time zone, so ``time`` must be in the time zone of the light.
    Raise ``ProtocolError`` if the year does not fit in the command.
    """
    year = time.year - _FIRST_YEAR
    if not 0 <= year <= 0xFF:
        raise ProtocolError(f"The clock command cannot contain the year {time.year}")
    return bytes(
        (
            _CLOCK_HEADER,
            year,
            time.month,
            time.day,
            time.isoweekday(),
            time.hour,
            time.minute,
            time.second,
        )
    )


def decode_status(data: bytes) -> Status:
    """Decode a complete status message.

    Raise ``IncompleteMessageError`` if more data is needed, and ``ProtocolError`` if the
    message is not a valid status.
    """
    reader = _Reader(data)
    if reader.take(1)[0] != _STATUS_HEADER:
        raise ProtocolError(f"Expected a status message, but received type 0x{data[0]:02X}")
    major, pairs = reader.head()
    if major != _MAP:
        raise ProtocolError("The status is not a CBOR map")

    values: dict[int, Value] = {}
    for _ in range(pairs):
        major, key = reader.head()
        if major != _UNSIGNED:
            raise ProtocolError("The status has a key that is not an unsigned integer")
        if key in values:
            raise ProtocolError(f"The status has key {key} more than once")
        values[key] = reader.value()
    if not reader.at_end:
        raise ProtocolError("The status has extra data at the end")

    mode = values.get(_MODE_KEY)
    if not isinstance(mode, int) or isinstance(mode, bool):
        raise ProtocolError("The status has no valid mode")
    return Status(mode=Mode(mode) if mode in Mode else mode, values=values)
