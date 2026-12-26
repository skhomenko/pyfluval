import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.descriptor import BleakGATTDescriptor
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError

from pyfluval import cli, discovery

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "Plant4.0_XXXXXX"
SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
DESCRIPTOR_UUID = "00002902-0000-1000-8000-00805f9b34fb"

Found = tuple[BLEDevice, AdvertisementData]


def advertise(address: str, name: str | None, rssi: int = -50) -> Found:
    advertisement = AdvertisementData(
        local_name=name,
        manufacturer_data={0x1234: b"\x01\xab"},
        service_data={},
        service_uuids=[SERVICE_UUID],
        tx_power=None,
        rssi=rssi,
        platform_data=(),
    )
    return BLEDevice(address, name, None), advertisement


LIGHT = advertise(ADDRESS, NAME)
OTHER = advertise("11:22:33:44:55:66", None, rssi=-80)


@pytest.fixture
def scanner(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the scanner with one that sees OTHER and LIGHT."""

    async def find(matches: Callable[..., bool], **_: float) -> BLEDevice | None:
        return next((device for device, adv in (OTHER, LIGHT) if matches(device, adv)), None)

    mock = MagicMock()
    mock.discover = AsyncMock(return_value={d.address: (d, adv) for d, adv in (OTHER, LIGHT)})
    mock.find_device_by_filter = AsyncMock(side_effect=find)
    monkeypatch.setattr(discovery, "BleakScanner", mock)
    return mock


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the client with one that has a single service."""
    service = BleakGATTService(None, 1, SERVICE_UUID)
    characteristic = BleakGATTCharacteristic(
        None, 2, CHARACTERISTIC_UUID, ["read", "notify"], lambda: 20, service
    )
    services = BleakGATTServiceCollection()
    services.add_service(service)
    services.add_characteristic(characteristic)
    services.add_descriptor(BleakGATTDescriptor(None, 3, DESCRIPTOR_UUID, characteristic))

    mock = MagicMock()
    mock.__aenter__.return_value = mock
    mock.services = services
    monkeypatch.setattr(discovery, "BleakClient", MagicMock(return_value=mock))
    return mock


def test_scan_sorts_by_signal(scanner: MagicMock) -> None:
    assert asyncio.run(discovery.scan(3)) == [LIGHT, OTHER]
    scanner.discover.assert_awaited_once_with(timeout=3, return_adv=True)


@pytest.mark.parametrize(
    ("selector", "expected"),
    [
        ({"address": ADDRESS.lower()}, LIGHT[0]),
        ({"name": NAME}, LIGHT[0]),
        ({"name": "Plant4.0_"}, None),
        ({"address": "00:00:00:00:00:00"}, None),
    ],
)
def test_find_device(
    scanner: MagicMock, selector: dict[str, str], expected: BLEDevice | None
) -> None:
    assert asyncio.run(discovery.find_device(**selector, scan_time=1)) is expected


@pytest.mark.parametrize("selector", [{}, {"address": ADDRESS, "name": NAME}])
def test_find_device_needs_one_selector(selector: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="exactly one"):
        asyncio.run(discovery.find_device(**selector, scan_time=1))


def test_scan_command(scanner: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["scan"]) == 0
    output = capsys.readouterr().out
    assert f"'{NAME}'\n  Address: {ADDRESS}\n  RSSI: -50 dBm\n" in output
    assert f"Service UUID: {SERVICE_UUID}" in output
    assert "Manufacturer data: 0x1234: 01 ab" in output
    assert "(no name)" in output


def test_scan_command_without_devices(
    scanner: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    scanner.discover.return_value = {}
    assert cli.main(["scan"]) == 1
    assert "No Bluetooth devices found" in capsys.readouterr().err


def test_info_command_only_lists_services(
    scanner: MagicMock, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["info", "--name", NAME]) == 0
    output = capsys.readouterr().out
    assert f"Service {SERVICE_UUID}" in output
    assert f"Characteristic {CHARACTERISTIC_UUID}" in output
    assert "Properties: notify, read" in output
    assert f"Descriptor {DESCRIPTOR_UUID}" in output
    client.__aexit__.assert_awaited_once()
    # The command must not read, write, subscribe or pair.
    assert client.method_calls == []


def test_info_command_device_not_found(
    scanner: MagicMock, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["info", "--name", "missing"]) == 1
    assert "Device not found" in capsys.readouterr().err
    client.__aenter__.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "message"), [(TimeoutError(), "timed out"), (BleakError("no radio"), "no radio")]
)
def test_info_command_reports_connection_errors(
    scanner: MagicMock,
    client: MagicMock,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    message: str,
) -> None:
    client.__aenter__.side_effect = error
    assert cli.main(["info", "--address", ADDRESS]) == 1
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["info"], ["info", "--name", "a", "--address", "b"]])
def test_invalid_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "1e309", "abc"])
def test_invalid_timeout(
    scanner: MagicMock, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["scan", f"--timeout={value}"])
    assert error.value.code == 2
    assert "argument --timeout" in capsys.readouterr().err
    scanner.discover.assert_not_awaited()
