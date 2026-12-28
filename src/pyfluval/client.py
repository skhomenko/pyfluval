"""Connect to a light and exchange messages."""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, tzinfo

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
    mode_name,
)

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

DEFAULT_RESPONSE_TIME = 10.0

# bleak has a limit for the connection itself, but not for all steps of the setup or its cleanup.
CONNECT_LIMIT = 60.0
CONNECT_CLEANUP_LIMIT = 20.0

# Longest time to disconnect. On Linux, bleak waits up to 10 seconds after BlueZ replies to the
# request, but it has no limit for the reply.
DISCONNECT_LIMIT = 15.0

# Disconnections that did not end in time. asyncio keeps only weak references to tasks.
_late_disconnections: set[asyncio.Task[None]] = set()

# bleak lists the services after it connects. On macOS, it stays connected if that fails or is
# cancelled. On Linux, bleak disconnects, and a second attempt would use its closed session.
_STAYS_CONNECTED_AFTER_FAILED_SETUP = sys.platform == "darwin"

_logger = logging.getLogger(__name__)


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

    async def set_pro(self) -> None:
        """Send the PRO command once, and read the status to confirm the change."""
        await self.write(SET_PRO, "PRO command")
        _logger.info("event=pro_sent")
        mode = (await self.read_status(skip_mode_only=True)).mode
        if mode != Mode.PRO:
            raise ProtocolError(
                f"The light did not change to PRO mode. Its mode is {mode_name(mode)}"
            )
        _logger.info("event=pro_confirmed")

    async def set_clock(self, time_zone: tzinfo | None = None) -> datetime:
        """Send the current time once and return it. The default is the zone of this computer."""
        # Scanning and connecting can take many seconds, so take the time only now.
        # The command has no fractions of a second.
        now = datetime.now().astimezone(time_zone).replace(microsecond=0)
        await self.write(encode_clock(now), "clock command")
        return now


def _finish_late_disconnection(task: asyncio.Task[None]) -> None:
    _late_disconnections.discard(task)
    if not task.cancelled() and (failure := task.exception()):
        _logger.warning(
            "event=late_disconnect_failed reason=%r", str(failure) or type(failure).__name__
        )


async def _disconnect(client: BleakClient, error: BaseException | None = None) -> None:
    """Disconnect within ``DISCONNECT_LIMIT``, also if the caller is cancelled meanwhile.

    A cancellation is raised again at the end. A failure is only logged, because the exchange is
    already complete or has its own ``error``, which must not be replaced. After the limit, the
    task is cancelled but can still run, and it is unknown whether the light is still connected.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + DISCONNECT_LIMIT
    task = asyncio.create_task(client.disconnect())
    cancellation: asyncio.CancelledError | None = None
    while not task.done() and (remaining := deadline - loop.time()) > 0:
        try:
            # Unlike "await task", this does not cancel the task.
            await asyncio.wait({task}, timeout=remaining)
        except asyncio.CancelledError as cancelled:
            cancellation = cancelled
    if not task.done():
        _late_disconnections.add(task)
        task.add_done_callback(_finish_late_disconnection)
        task.cancel()
        _logger.warning("event=disconnect_failed reason='timed out, the light may be connected'")
    elif task.cancelled():
        _logger.warning("event=disconnect_failed reason='cancelled'")
    elif failure := task.exception():
        _logger.warning("event=disconnect_failed reason=%r", str(failure) or type(failure).__name__)
    if cancellation:
        if isinstance(error, Exception):
            # The cancellation replaces this error, so log it here.
            _logger.warning("event=exchange_failed reason=%r", str(error) or type(error).__name__)
        raise cancellation


@asynccontextmanager
async def _open(device: BLEDevice) -> AsyncIterator[BleakClient]:
    """Connect to the device and always disconnect, also if the connection setup fails."""
    client = BleakClient(device)
    try:
        # The outer limit interrupts the cleanup in bleak if it hangs after the inner limit.
        async with (
            asyncio.timeout(CONNECT_LIMIT + CONNECT_CLEANUP_LIMIT),
            asyncio.timeout(CONNECT_LIMIT),
        ):
            await client.connect()
    except BaseException as error:
        if _STAYS_CONNECTED_AFTER_FAILED_SETUP and client.is_connected:
            await _disconnect(client, error)
        raise
    try:
        yield client
    except BaseException as error:
        await _disconnect(client, error)
        raise
    await _disconnect(client)


@asynccontextmanager
async def _connect(device: BLEDevice, response_time: float) -> AsyncIterator[_Connection]:
    """Connect to the light. The complete exchange must finish in ``response_time`` seconds."""
    async with _open(device) as client:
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
            await connection.set_pro()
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
        return await connection.set_clock()


async def repair(
    device: BLEDevice,
    time_zone: tzinfo,
    *,
    restore_pro: bool = True,
    response_time: float = DEFAULT_RESPONSE_TIME,
    on_repaired: Callable[[], None] | None = None,
) -> None:
    """Set PRO mode if needed and set the clock, in one connection.

    The clock gets the current time in ``time_zone``, also if ``restore_pro`` is false and the
    light stays in another mode. Each command is sent once and never repeated. This logs each
    action when it is done, so that the log is complete if a later step fails.
    Raise the same errors as ``set_pro`` and ``sync_clock``.

    This calls ``on_repaired`` before it disconnects. A caller can then know that the repair is
    complete, also if it is cancelled during the disconnection.
    """
    async with _connect(device, response_time) as connection:
        await connection.subscribe()
        mode = (await connection.read_status()).mode
        _logger.info("event=mode_read mode=%r", mode_name(mode))
        if mode != Mode.PRO and restore_pro:
            await connection.set_pro()
        sent = await connection.set_clock(time_zone)
        _logger.info("event=clock_sent time=%s", sent.isoformat())
        if on_repaired is not None:
            on_repaired()
