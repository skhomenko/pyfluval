import asyncio
import gc
import os
from collections.abc import Callable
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
    """Stands in for BleakClient and sends ``reply`` after each write."""

    def __init__(self) -> None:
        self.services = make_services(OTHER_SERVICE, FLUVAL_SERVICE)
        self.early: list[bytes] = []
        self.reply: list[bytes] = [PRO_STATUS]
        self.connect_error: Exception | None = None
        self.write_error: Exception | None = None
        self.subscribe_hangs = False
        self.write_hangs = False
        self.calls: list[tuple[object, ...]] = []
        self._notify: Callable[[object, bytearray], None] | None = None

    async def __aenter__(self) -> "FakeLight":
        if self.connect_error:
            raise self.connect_error
        self.calls.append(("connect",))
        return self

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
        assert self._notify is not None
        for part in self.reply:
            self._notify(None, bytearray(part))
        if self.write_hangs:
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
