from datetime import datetime

import pytest

from pyfluval.protocol import (
    SET_PRO,
    STATUS_REQUEST,
    IncompleteMessageError,
    Mode,
    ProtocolError,
    decode_status,
    encode_clock,
)

# Synthetic values. {0: 14, 1: 2, 2: true, 3: 500, 8: 3 bytes, 13: 24 bytes}
STATUS = bytes.fromhex("d2 a6 00 0e 01 02 02 f5 03 19 01f4 08 43 010203 0d 58 18") + bytes(24)


def test_status_request() -> None:
    assert STATUS_REQUEST == b"\xd0\xff"


def test_set_pro() -> None:
    assert SET_PRO == b"\xd1\xa1\x01\x02"


@pytest.mark.parametrize(
    ("time", "message"),
    [
        (datetime(2026, 10, 7, 19, 42, 0), "cd 1a 0a 07 03 13 2a 00"),
        (datetime(2026, 10, 5, 0, 0, 0), "cd 1a 0a 05 01 00 00 00"),  # Monday
        (datetime(2026, 10, 11, 23, 59, 59), "cd 1a 0a 0b 07 17 3b 3b"),  # Sunday
        (datetime(2000, 1, 1), "cd 00 01 01 06 00 00 00"),
        (datetime(2255, 12, 31), "cd ff 0c 1f 01 00 00 00"),
    ],
)
def test_encode_clock(time: datetime, message: str) -> None:
    assert encode_clock(time) == bytes.fromhex(message)


@pytest.mark.parametrize("year", [1999, 2256])
def test_encode_clock_rejects_years_that_do_not_fit(year: int) -> None:
    with pytest.raises(ProtocolError, match=f"year {year}"):
        encode_clock(datetime(year, 1, 1))


def test_decode_status() -> None:
    status = decode_status(STATUS)
    assert status.mode is Mode.PRO
    assert status.values == {0: 14, 1: 2, 2: True, 3: 500, 8: b"\x01\x02\x03", 13: bytes(24)}


@pytest.mark.parametrize(
    ("value", "mode"), [("00", Mode.MANUAL), ("01", Mode.AUTO), ("02", Mode.PRO)]
)
def test_modes(value: str, mode: Mode) -> None:
    assert decode_status(bytes.fromhex(f"d2 a1 01 {value}")).mode is mode


def test_unknown_mode() -> None:
    mode = decode_status(bytes.fromhex("d2 a1 01 07")).mode
    assert mode == 7
    assert not isinstance(mode, Mode)


def test_every_shorter_message_is_incomplete() -> None:
    for length in range(len(STATUS)):
        with pytest.raises(IncompleteMessageError):
            decode_status(STATUS[:length])


@pytest.mark.parametrize(
    ("message", "error"),
    [
        ("d3 a1 01 02", "type 0xD3"),
        ("d2 81 01", "not a CBOR map"),
        ("d2 a1 41 01 02", "key"),
        ("d2 a1 01 61 61", "CBOR type 3"),
        ("d2 a1 01 f6", "CBOR type 7"),
        ("d2 a1 01 f9 00 00", "CBOR item 0xF9"),
        ("d2 bf 01 02 ff", "CBOR item 0xBF"),
        ("d2 a1 01 02 00", "extra data"),
        ("d2 a2 01 00 01 02", "key 1 more than once"),
        ("d2 a0", "no valid mode"),
        ("d2 a1 01 f5", "no valid mode"),
        ("d2 a1 01 41 02", "no valid mode"),
    ],
)
def test_invalid_status(message: str, error: str) -> None:
    with pytest.raises(ProtocolError, match=error) as raised:
        decode_status(bytes.fromhex(message))
    assert not isinstance(raised.value, IncompleteMessageError)
