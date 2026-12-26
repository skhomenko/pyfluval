"""Connect to a light and exchange messages."""

import asyncio

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice

from pyfluval.protocol import (
    STATUS_REQUEST,
    IncompleteMessageError,
    ProtocolError,
    Status,
    decode_status,
)

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

DEFAULT_RESPONSE_TIME = 10.0


async def read_status(device: BLEDevice, response_time: float = DEFAULT_RESPONSE_TIME) -> Status:
    """Connect to the light, request its status, and disconnect.

    This writes the status request to the light. It does not change any setting.
    Raise ``TimeoutError`` if the exchange takes longer than ``response_time`` seconds,
    and ``ProtocolError`` if the device has no Fluval service or the reply is not a valid status.
    """
    received = bytearray()
    notifications: asyncio.Queue[bytearray] = asyncio.Queue()
    requested = False

    def on_notification(_: BleakGATTCharacteristic, data: bytearray) -> None:
        # Anything that arrives before the request is not a reply to it.
        if requested:
            notifications.put_nowait(data)

    async with BleakClient(device) as client:
        # Other services can use the same characteristic UUIDs, so look only in this one.
        service = client.services.get_service(SERVICE_UUID)
        notify = service.get_characteristic(NOTIFY_UUID) if service else None
        write = service.get_characteristic(WRITE_UUID) if service else None
        if notify is None or write is None:
            raise ProtocolError("The device does not have the expected Fluval service")
        waiting_for = "the subscription to notifications"
        try:
            async with asyncio.timeout(response_time):
                await client.start_notify(notify, on_notification)
                waiting_for = "the light to confirm the status request"
                # The reply can arrive before the write is confirmed.
                requested = True
                await client.write_gatt_char(write, STATUS_REQUEST, response=True)
                waiting_for = "a complete status"
                while True:
                    received.extend(await notifications.get())
                    try:
                        return decode_status(bytes(received))
                    except IncompleteMessageError:
                        pass  # The rest arrives in the next notification.
        except TimeoutError:
            raise TimeoutError(
                f"timed out after {response_time:g} seconds while waiting for {waiting_for}"
            ) from None
