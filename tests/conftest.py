"""A fake light for tests without Bluetooth."""

import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection

from pyfluval import client, discovery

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
        self.setup_hangs = False
        self.setup_error: Exception | None = None
        self.disconnect_error: Exception | None = None
        self.disconnect_hangs = False
        self.disconnect_time = 0.0
        self.on_disconnect: Callable[[], object] = lambda: None
        self.is_connected = False
        self.write_error: Exception | None = None
        self.subscribe_hangs = False
        self.write_hangs = False
        self.hangs_on: bytes | None = None
        self.calls: list[tuple[object, ...]] = []
        self._notify: Callable[[object, bytearray], None] | None = None

    async def connect(self) -> None:
        if self.connect_error:
            raise self.connect_error
        self.calls.append(("connect",))
        self.is_connected = True
        # On macOS, bleak lists the services after it connects, and stays connected if this fails.
        if self.setup_hangs:
            await asyncio.Event().wait()
        if self.setup_error:
            raise self.setup_error

    @property
    def writes(self) -> list[object]:
        assert all(call[2] == WRITE for call in self.calls if call[0] == "write")
        return [call[3] for call in self.calls if call[0] == "write"]

    async def disconnect(self) -> None:
        self.calls.append(("disconnect",))
        self.on_disconnect()
        if self.disconnect_time:
            await asyncio.sleep(self.disconnect_time)
        if self.disconnect_hangs:
            await asyncio.Event().wait()
        if self.disconnect_error:
            raise self.disconnect_error
        self.is_connected = False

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
