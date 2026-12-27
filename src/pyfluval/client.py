"""Connect to a light and exchange messages."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice

from pyfluval.protocol import (
    SET_PRO,
    STATUS_REQUEST,
    IncompleteMessageError,
    Mode,
    ProtocolError,
    Status,
    decode_status,
    encode_clock,
)

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

DEFAULT_RESPONSE_TIME = 10.0


class _Connection:
    """Exchange messages with a connected light."""

    def __init__(self, client: BleakClient) -> None:
        # Other services can use the same characteristic UUIDs, so look only in this one.
        service = client.services.get_service(SERVICE_UUID)
        notify = service.get_characteristic(NOTIFY_UUID) if service else None
        write = service.get_characteristic(WRITE_UUID) if service else None
        if notify is None or write is None:
            raise ProtocolError("The device does not have the expected Fluval service")
        self._client = client
        self._notify = notify
        self._write = write
        self._notifications: asyncio.Queue[bytearray] = asyncio.Queue()
        self.waiting_for = ""

    async def subscribe(self) -> None:
        self.waiting_for = "the subscription to notifications"
        await self._client.start_notify(self._notify, self._on_notification)

    def _on_notification(self, _: BleakGATTCharacteristic, data: bytearray) -> None:
        self._notifications.put_nowait(data)

    async def write(self, message: bytes, description: str) -> None:
        self.waiting_for = f"the light to confirm the {description}"
        await self._client.write_gatt_char(self._write, message, response=True)

    async def read_status(self, *, skip_mode_only: bool = False) -> Status:
        """Request the status and return the reply.

        After a mode change, the light sends a status that contains only the mode. It can arrive
        late, and it is not the reply to the request. ``skip_mode_only`` ignores such a message.
        """
        # Anything that arrives before the request is not a reply to it.
        self._notifications = asyncio.Queue()
        await self.write(STATUS_REQUEST, "status request")
        self.waiting_for = "a complete status"
        received = bytearray()
        while True:
            received.extend(await self._notifications.get())
            try:
                status = decode_status(bytes(received))
            except IncompleteMessageError:
                continue  # The rest arrives in the next notification.
            if skip_mode_only and len(status.values) == 1:
                received.clear()
                continue
            return status


@asynccontextmanager
async def _connect(device: BLEDevice, response_time: float) -> AsyncIterator[_Connection]:
    """Connect to the light. The complete exchange must finish in ``response_time`` seconds."""
    async with BleakClient(device) as client:
        connection = _Connection(client)
        try:
            async with asyncio.timeout(response_time):
                yield connection
        except TimeoutError:
            raise TimeoutError(
                f"timed out after {response_time:g} seconds "
                f"while waiting for {connection.waiting_for}"
            ) from None


async def read_status(device: BLEDevice, response_time: float = DEFAULT_RESPONSE_TIME) -> Status:
    """Connect to the light, request its status, and disconnect.

    This writes the status request to the light. It does not change any setting.
    Raise ``TimeoutError`` if the exchange takes longer than ``response_time`` seconds,
    and ``ProtocolError`` if the device has no Fluval service or the reply is not a valid status.
    """
    async with _connect(device, response_time) as connection:
        await connection.subscribe()
        return await connection.read_status()


async def set_pro(device: BLEDevice, response_time: float = DEFAULT_RESPONSE_TIME) -> Mode | int:
    """Connect to the light, set PRO mode if needed, and disconnect. Return the previous mode.

    If the light is already in PRO mode, this sends no control command. Otherwise it sends the
    command once, and reads the status again to confirm the change. It never repeats the command.
    Raise the same errors as ``read_status``, and ``ProtocolError`` if the light accepts the
    command but does not change to PRO mode.
    """
    async with _connect(device, response_time) as connection:
        await connection.subscribe()
        previous = (await connection.read_status()).mode
        if previous != Mode.PRO:
            await connection.write(SET_PRO, "PRO command")
            mode = (await connection.read_status(skip_mode_only=True)).mode
            if mode != Mode.PRO:
                name = mode.name if isinstance(mode, Mode) else f"unknown ({mode})"
                raise ProtocolError(f"The light did not change to PRO mode. Its mode is {name}")
        return previous


async def sync_clock(device: BLEDevice, response_time: float = DEFAULT_RESPONSE_TIME) -> datetime:
    """Connect to the light, set its clock to the local time of this computer, and disconnect.

    Return the time that was sent. Its UTC offset is that of this computer and is not sent. The
    light only acknowledges the write. Its clock cannot be read, so this does not verify that the
    clock changed. It sends the command once and never repeats it.
    Raise ``TimeoutError`` if the exchange takes longer than ``response_time`` seconds, and
    ``ProtocolError`` if the device has no Fluval service or the year does not fit in the command.
    """
    async with _connect(device, response_time) as connection:
        # Scanning and connecting can take many seconds, so take the time only now.
        # The command has no fractions of a second.
        now = datetime.now().astimezone().replace(microsecond=0)
        await connection.write(encode_clock(now), "clock command")
        return now
