"""Find Bluetooth devices and list their GATT services.

Nothing in this module writes to a characteristic or subscribes to notifications.
"""

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.backends.service import BleakGATTServiceCollection

# A Plant 4.0 did not appear in every 10-second scan.
DEFAULT_SCAN_TIME = 30.0


async def scan(scan_time: float = DEFAULT_SCAN_TIME) -> list[tuple[BLEDevice, AdvertisementData]]:
    """Scan for ``scan_time`` seconds and return all devices, strongest signal first."""
    found = await BleakScanner.discover(timeout=scan_time, return_adv=True)
    return sorted(found.values(), key=lambda item: item[1].rssi, reverse=True)


async def find_device(
    *,
    address: str | None = None,
    name: str | None = None,
    scan_time: float = DEFAULT_SCAN_TIME,
) -> BLEDevice | None:
    """Return the first device that matches, or ``None`` if none is found in time.

    Give exactly one of ``address`` and ``name``. On macOS, ``address`` is the UUID that
    the system assigns to the device. ``name`` must be the full device name.
    """
    if (address is None) == (name is None):
        raise ValueError("Give exactly one of address and name")

    def matches(device: BLEDevice, advertisement: AdvertisementData) -> bool:
        if address is not None:
            return device.address.lower() == address.lower()
        return name in (advertisement.local_name, device.name)

    return await BleakScanner.find_device_by_filter(matches, timeout=scan_time)


async def list_services(device: BLEDevice) -> BleakGATTServiceCollection:
    """Connect to the device, list its GATT services, and disconnect."""
    async with BleakClient(device) as client:
        return client.services
