import asyncio
import gc
import os
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError

from pyfluval import cli, client, discovery
from pyfluval.protocol import Mode, ProtocolError

DEVICE = BLEDevice("AA:BB:CC:DD:EE:FF", "Plant4.0_XXXXXX", None)
PRO_STATUS = bytes.fromhex("d2 a3 01 02 02 f5 08 43 010203")
MANUAL_STATUS = bytes.fromhex("d2 a3 01 00 02 f5 08 43 010203")
MODE_ONLY_PRO = bytes.fromhex("d2 a1 01 02")

REQUEST = b"\xd0\xff"
PRO_COMMAND = b"\xd1\xa1\x01\x02"
CLOCK_COMMAND = bytes.fromhex("cd 1a 0a 07 03 13 2a 00")

FLUVAL_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
OTHER_SERVICE = "0000aaaa-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"


def make_services(*uuids: str) -> BleakGATTServiceCollection:
    """Return services that all contain the same two characteristic UUIDs."""
    services = BleakGATTServiceCollection()
    for index, uuid in enumerate(uuids):
        handle = 10 * index + 1
        service = BleakGATTService(None, handle, uuid)
        services.add_service(service)
        for offset, characteristic in enumerate([NOTIFY, WRITE], start=1):
            services.add_characteristic(
                BleakGATTCharacteristic(
                    None, handle + offset, characteristic, ["notify", "write"], lambda: 20, service
                )
            )
    return services


class FakeLight:
    """Stands in for BleakClient.

    It sends the next item of ``replies`` after each write, or ``reply`` if none is left.
    """

    def __init__(self) -> None:
        self.services = make_services(OTHER_SERVICE, FLUVAL_SERVICE)
        self.early: list[bytes] = []
        self.reply: list[bytes] = [PRO_STATUS]
        self.replies: list[list[bytes]] = []
        self.connect_error: Exception | None = None
        self.write_error: Exception | None = None
        self.subscribe_hangs = False
        self.write_hangs = False
        self.hangs_on: bytes | None = None
        self.calls: list[tuple[object, ...]] = []
        self._notify: Callable[[object, bytearray], None] | None = None

    async def __aenter__(self) -> "FakeLight":
        if self.connect_error:
            raise self.connect_error
        self.calls.append(("connect",))
        return self

    @property
    def writes(self) -> list[object]:
        assert all(call[2] == WRITE for call in self.calls if call[0] == "write")
        return [call[3] for call in self.calls if call[0] == "write"]

    async def __aexit__(self, *_: object) -> None:
        self.calls.append(("disconnect",))

    async def start_notify(
        self,
        characteristic: BleakGATTCharacteristic,
        callback: Callable[[object, bytearray], None],
    ) -> None:
        self.calls.append(("subscribe", characteristic.service_uuid, characteristic.uuid))
        if self.subscribe_hangs:
            await asyncio.Event().wait()
        self._notify = callback
        for part in self.early:
            callback(None, bytearray(part))

    async def write_gatt_char(
        self, characteristic: BleakGATTCharacteristic, data: bytes, response: bool
    ) -> None:
        self.calls.append(
            ("write", characteristic.service_uuid, characteristic.uuid, data, response)
        )
        if self._notify is not None:
            for part in self.replies.pop(0) if self.replies else self.reply:
                self._notify(None, bytearray(part))
        if self.write_hangs or data == self.hangs_on:
            await asyncio.Event().wait()
        if self.write_error:
            raise self.write_error


@pytest.fixture
def light(monkeypatch: pytest.MonkeyPatch) -> FakeLight:
    fake = FakeLight()
    monkeypatch.setattr(client, "BleakClient", MagicMock(return_value=fake))
    monkeypatch.setattr(discovery, "find_device", AsyncMock(return_value=DEVICE))
    return fake


def test_read_status_only_sends_the_request(light: FakeLight) -> None:
    assert asyncio.run(client.read_status(DEVICE)).mode is Mode.PRO
    assert light.calls == [
        ("connect",),
        ("subscribe", FLUVAL_SERVICE, NOTIFY),
        ("write", FLUVAL_SERVICE, WRITE, b"\xd0\xff", True),
        ("disconnect",),
    ]


def test_read_status_needs_the_fluval_service(light: FakeLight) -> None:
    light.services = make_services(OTHER_SERVICE)
    with pytest.raises(ProtocolError, match="expected Fluval service"):
        asyncio.run(client.read_status(DEVICE))
    assert light.calls == [("connect",), ("disconnect",)]


@pytest.mark.parametrize("early", [bytes.fromhex("d2 a1 01 00"), b"\xd3\x00"])
def test_read_status_ignores_notifications_before_the_request(
    light: FakeLight, early: bytes
) -> None:
    light.early = [early]
    assert asyncio.run(client.read_status(DEVICE)).mode is Mode.PRO


def test_read_status_joins_notifications(light: FakeLight) -> None:
    # The part after the complete status must be ignored.
    light.reply = [PRO_STATUS[:1], PRO_STATUS[1:7], PRO_STATUS[7:], b"\x00"]
    assert asyncio.run(client.read_status(DEVICE)).mode is Mode.PRO


@pytest.mark.parametrize("reply", [[], [PRO_STATUS[:-1]]])
def test_read_status_times_out(light: FakeLight, reply: list[bytes]) -> None:
    light.reply = reply
    with pytest.raises(TimeoutError, match="waiting for a complete status"):
        asyncio.run(client.read_status(DEVICE, response_time=0.01))
    assert light.calls[-1] == ("disconnect",)


def test_read_status_reports_unconfirmed_write_after_complete_reply(light: FakeLight) -> None:
    light.reply = [PRO_STATUS]
    light.write_hangs = True
    with pytest.raises(TimeoutError, match="waiting for the light to confirm the status request"):
        asyncio.run(client.read_status(DEVICE, response_time=0.01))
    assert light.calls[-1] == ("disconnect",)


def test_read_status_reports_subscription_timeout(light: FakeLight) -> None:
    light.subscribe_hangs = True
    with pytest.raises(TimeoutError, match="waiting for the subscription"):
        asyncio.run(client.read_status(DEVICE, response_time=0.01))
    assert [call[0] for call in light.calls] == ["connect", "subscribe", "disconnect"]


def test_read_status_disconnects_after_invalid_reply(light: FakeLight) -> None:
    light.reply = [b"\xd3\x00"]
    with pytest.raises(ProtocolError):
        asyncio.run(client.read_status(DEVICE))
    assert light.calls[-1] == ("disconnect",)


def test_read_status_reports_write_error_after_invalid_reply(
    light: FakeLight, caplog: pytest.LogCaptureFixture
) -> None:
    light.reply = [b"\xd3\x00"]
    light.write_error = BleakError("write failed")
    with pytest.raises(BleakError, match="write failed"):
        asyncio.run(client.read_status(DEVICE))
    gc.collect()
    assert light.calls[-1] == ("disconnect",)
    # asyncio logs exceptions that nothing retrieved.
    assert caplog.records == []


@pytest.mark.parametrize(
    ("value", "output"),
    [(0, "MANUAL"), (1, "AUTO"), (2, "PRO"), (7, "unknown (7)")],
)
def test_status_command(
    light: FakeLight, capsys: pytest.CaptureFixture[str], value: int, output: str
) -> None:
    light.reply = [bytes([0xD2, 0xA1, 0x01, value])]
    assert cli.main(["status", "--name", "Plant4.0_XXXXXX"]) == 0
    assert capsys.readouterr().out == f"Mode: {output}\n"


def test_status_command_device_not_found(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(discovery, "find_device", AsyncMock(return_value=None))
    assert cli.main(["status", "--name", "missing"]) == 1
    assert "Device not found" in capsys.readouterr().err
    assert light.calls == []


def test_status_command_reports_invalid_reply(
    light: FakeLight, capsys: pytest.CaptureFixture[str]
) -> None:
    light.reply = [b"\xd3\x00"]
    assert cli.main(["status", "--name", "Plant4.0_XXXXXX"]) == 1
    assert "Error: Expected a status message" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("error", "message"),
    [(TimeoutError(), "connection timed out"), (TimeoutError("no status"), "no status")],
)
def test_status_command_reports_timeouts(
    light: FakeLight, capsys: pytest.CaptureFixture[str], error: Exception, message: str
) -> None:
    light.connect_error = error
    assert cli.main(["status", "--name", "Plant4.0_XXXXXX"]) == 1
    assert message in capsys.readouterr().err


def test_set_pro_sends_no_control_command_if_already_pro(light: FakeLight) -> None:
    assert asyncio.run(client.set_pro(DEVICE)) is Mode.PRO
    assert light.writes == [REQUEST]
    assert light.calls[-1] == ("disconnect",)


@pytest.mark.parametrize("mode", [0, 1, 7])
def test_set_pro_writes_once_and_confirms(light: FakeLight, mode: int) -> None:
    before = bytes([0xD2, 0xA2, 0x01, mode, 0x02, 0xF5])
    light.replies = [[before], [MODE_ONLY_PRO], [PRO_STATUS]]
    assert asyncio.run(client.set_pro(DEVICE)) == mode
    assert light.calls == [
        ("connect",),
        ("subscribe", FLUVAL_SERVICE, NOTIFY),
        ("write", FLUVAL_SERVICE, WRITE, REQUEST, True),
        ("write", FLUVAL_SERVICE, WRITE, PRO_COMMAND, True),
        ("write", FLUVAL_SERVICE, WRITE, REQUEST, True),
        ("disconnect",),
    ]


def test_set_pro_does_not_accept_the_mode_only_message_as_confirmation(light: FakeLight) -> None:
    light.replies = [[MANUAL_STATUS], [], [MODE_ONLY_PRO, MANUAL_STATUS]]
    with pytest.raises(ProtocolError, match="did not change to PRO mode"):
        asyncio.run(client.set_pro(DEVICE))
    assert light.writes == [REQUEST, PRO_COMMAND, REQUEST]


@pytest.mark.parametrize(
    ("hangs_on", "replies", "message", "writes"),
    [
        (PRO_COMMAND, [[MANUAL_STATUS]], "confirm the PRO command", [REQUEST, PRO_COMMAND]),
        (None, [[MANUAL_STATUS], [], []], "complete status", [REQUEST, PRO_COMMAND, REQUEST]),
    ],
)
def test_set_pro_does_not_repeat_the_command_after_a_timeout(
    light: FakeLight,
    hangs_on: bytes | None,
    replies: list[list[bytes]],
    message: str,
    writes: list[bytes],
) -> None:
    light.hangs_on = hangs_on
    light.replies = replies
    with pytest.raises(TimeoutError, match=message):
        asyncio.run(client.set_pro(DEVICE, response_time=0.01))
    assert light.writes == writes
    assert light.calls[-1] == ("disconnect",)


@pytest.mark.parametrize(
    ("replies", "output"),
    [
        ([[PRO_STATUS]], "Mode: PRO (already set)\n"),
        ([[MANUAL_STATUS], [MODE_ONLY_PRO], [PRO_STATUS]], "Mode: PRO (was MANUAL)\n"),
    ],
)
def test_mode_pro_command(
    light: FakeLight, capsys: pytest.CaptureFixture[str], replies: list[list[bytes]], output: str
) -> None:
    light.replies = replies
    assert cli.main(["mode", "pro", "--name", "Plant4.0_XXXXXX"]) == 0
    assert capsys.readouterr().out == output


def test_mode_pro_command_reports_failed_confirmation(
    light: FakeLight, capsys: pytest.CaptureFixture[str]
) -> None:
    light.reply = [MANUAL_STATUS]
    assert cli.main(["mode", "pro", "--name", "Plant4.0_XXXXXX"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Error: The light did not change to PRO mode. Its mode is MANUAL" in captured.err


@pytest.mark.parametrize("arguments", [[], ["manual"], ["auto"]])
def test_mode_command_accepts_only_pro(light: FakeLight, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["mode", *arguments, "--name", "Plant4.0_XXXXXX"])
    assert error.value.code == 2
    assert light.calls == []


@pytest.fixture
def clock(light: FakeLight, monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Set the local time to 2026-10-07 19:42:00 at UTC-04:00, and record when it is read."""

    def now() -> datetime:
        light.calls.append(("read the time",))
        return datetime(2026, 10, 7, 19, 42, 0, 999_999)

    mock = MagicMock()
    mock.now.side_effect = now
    monkeypatch.setattr(client, "datetime", mock)
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "XXX4")  # POSIX format: 4 hours behind UTC.
        time.tzset()
        yield mock
    time.tzset()


def test_sync_clock_takes_the_time_after_connecting_and_writes_once(
    light: FakeLight, clock: MagicMock
) -> None:
    sent = asyncio.run(client.sync_clock(DEVICE))
    assert sent.replace(tzinfo=None) == datetime(2026, 10, 7, 19, 42, 0)
    assert sent.utcoffset() == timedelta(hours=-4)
    assert light.calls == [
        ("connect",),
        ("read the time",),
        ("write", FLUVAL_SERVICE, WRITE, CLOCK_COMMAND, True),
        ("disconnect",),
    ]


def test_sync_clock_does_not_repeat_the_command_after_a_timeout(
    light: FakeLight, clock: MagicMock
) -> None:
    light.write_hangs = True
    with pytest.raises(TimeoutError, match="confirm the clock command"):
        asyncio.run(client.sync_clock(DEVICE, response_time=0.01))
    assert light.writes == [CLOCK_COMMAND]
    assert light.calls[-1] == ("disconnect",)


def test_clock_sync_command(
    light: FakeLight, clock: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["clock", "sync", "--name", "Plant4.0_XXXXXX"]) == 0
    assert capsys.readouterr().out == (
        "The light acknowledged the clock command: 2026-10-07 19:42:00 (UTC-04:00)\n"
        "The clock of the light cannot be read, so the change is not verified.\n"
    )
    assert light.writes == [CLOCK_COMMAND]


def test_clock_sync_command_reports_write_error(
    light: FakeLight, clock: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    light.write_error = BleakError("write failed")
    assert cli.main(["clock", "sync", "--name", "Plant4.0_XXXXXX"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Error: write failed" in captured.err
    assert light.writes == [CLOCK_COMMAND]


def test_clock_sync_command_sends_nothing_if_the_year_does_not_fit(
    light: FakeLight, clock: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    clock.now.side_effect = [datetime(1999, 12, 31)]
    assert cli.main(["clock", "sync", "--name", "Plant4.0_XXXXXX"]) == 1
    assert "year 1999" in capsys.readouterr().err
    assert light.writes == []


@pytest.mark.parametrize("arguments", [[], ["read"]])
def test_clock_command_accepts_only_sync(light: FakeLight, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["clock", *arguments, "--name", "Plant4.0_XXXXXX"])
    assert error.value.code == 2
    assert light.calls == []


@pytest.mark.hardware
def test_read_status_from_light() -> None:
    """Write one status request to the light. This does not change the mode or any setting."""
    name = os.environ.get("PYFLUVAL_TEST_NAME")
    if not name:
        pytest.skip("Set PYFLUVAL_TEST_NAME to the full device name")

    async def read() -> Mode | int:
        device = await discovery.find_device(name=name, scan_time=60)
        assert device is not None, "Light not found"
        return (await client.read_status(device)).mode

    assert isinstance(asyncio.run(read()), Mode)


@pytest.mark.hardware
def test_set_pro_on_light() -> None:
    """Write the PRO command to the light if it is not in PRO mode. The light stays in PRO mode."""
    name = os.environ.get("PYFLUVAL_TEST_NAME")
    if not name or os.environ.get("PYFLUVAL_TEST_SET_PRO") != "1":
        pytest.skip("Set PYFLUVAL_TEST_NAME, and PYFLUVAL_TEST_SET_PRO=1 to allow a mode change")

    async def set_and_read() -> Mode | int:
        device = await discovery.find_device(name=name, scan_time=60)
        assert device is not None, "Light not found"
        await client.set_pro(device)
        return (await client.read_status(device)).mode

    assert asyncio.run(set_and_read()) is Mode.PRO


@pytest.mark.hardware
def test_sync_clock_on_light() -> None:
    """Write the local time to the clock of the light once. The mode and schedule must not change.

    The light stays in its current mode.
    """
    name = os.environ.get("PYFLUVAL_TEST_NAME")
    if not name or os.environ.get("PYFLUVAL_TEST_SYNC_CLOCK") != "1":
        pytest.skip("Set PYFLUVAL_TEST_NAME, and PYFLUVAL_TEST_SYNC_CLOCK=1 to set the clock")

    async def sync() -> None:
        device = await discovery.find_device(name=name, scan_time=60)
        assert device is not None, "Light not found"
        before = await client.read_status(device)
        await client.sync_clock(device)
        after = await client.read_status(device)
        # Do not let pytest print the values, because they contain the schedule.
        unchanged = before.values == after.values
        assert unchanged, "The status changed"

    asyncio.run(sync())
