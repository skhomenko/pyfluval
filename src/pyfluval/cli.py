"""Command line interface."""

import argparse
import asyncio
import logging
import math
import os
import re
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.backends.service import BleakGATTServiceCollection
from bleak.exc import BleakError

from pyfluval import client, discovery, monitor
from pyfluval.config import ConfigError, load_config
from pyfluval.protocol import Mode, ProtocolError, Status, mode_name


def _positive_seconds(value: str) -> float:
    seconds = float(value)
    if not (math.isfinite(seconds) and seconds > 0):
        raise argparse.ArgumentTypeError("must be a finite number greater than 0")
    return seconds


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pyfluval", description="Tools for Fluval aquarium lights over Bluetooth Low Energy."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    timeout = argparse.ArgumentParser(add_help=False)
    timeout.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=discovery.DEFAULT_SCAN_TIME,
        metavar="SECONDS",
        help="scan time in seconds (default: %(default)s)",
    )

    commands.add_parser("scan", parents=[timeout], help="list Bluetooth devices in range")

    device = argparse.ArgumentParser(add_help=False)
    selector = device.add_mutually_exclusive_group(required=True)
    selector.add_argument("--address", help="Bluetooth address, or the device UUID on macOS")
    selector.add_argument("--name", help="full device name")

    commands.add_parser(
        "info", parents=[timeout, device], help="connect to a device and list its GATT services"
    )
    commands.add_parser(
        "status", parents=[timeout, device], help="connect to a light and show its mode"
    )
    mode = commands.add_parser(
        "mode", parents=[timeout, device], help="connect to a light and set its mode"
    )
    mode.add_argument("mode", choices=["pro"], help="the mode to set")
    clock = commands.add_parser(
        "clock", parents=[timeout, device], help="connect to a light and set its clock"
    )
    clock.add_argument(
        "action", choices=["sync"], help="set the clock to the local time of this computer"
    )
    monitoring = commands.add_parser(
        "monitor", help="keep a light in PRO mode with the correct clock, until stopped"
    )
    monitoring.add_argument(
        "--config", type=Path, required=True, metavar="PATH", help="TOML file with the settings"
    )
    monitoring.add_argument("--once", action="store_true", help="run one cycle and exit")
    return parser


def _print_device(device: BLEDevice, advertisement: AdvertisementData) -> None:
    # repr() escapes control characters, because any nearby device can choose its name.
    name = advertisement.local_name or device.name
    print(repr(name) if name else "(no name)")
    print(f"  Address: {device.address}")
    print(f"  RSSI: {advertisement.rssi} dBm")
    for uuid in advertisement.service_uuids:
        print(f"  Service UUID: {uuid}")
    for company_id, data in advertisement.manufacturer_data.items():
        print(f"  Manufacturer data: 0x{company_id:04X}: {data.hex(' ')}")


def _print_services(services: BleakGATTServiceCollection) -> None:
    for service in services:
        print(f"Service {service.uuid} ({service.description})")
        for characteristic in service.characteristics:
            print(f"  Characteristic {characteristic.uuid} ({characteristic.description})")
            # bleak does not return the properties in a stable order.
            print(f"    Properties: {', '.join(sorted(characteristic.properties))}")
            for descriptor in characteristic.descriptors:
                print(f"    Descriptor {descriptor.uuid} ({descriptor.description})")


def _print_status(status: Status) -> None:
    print(f"Mode: {mode_name(status.mode)}")


def _print_mode_change(previous: Mode | int) -> None:
    detail = "already set" if previous == Mode.PRO else f"was {mode_name(previous)}"
    print(f"Mode: PRO ({detail})")


def _print_clock_sync(sent: datetime) -> None:
    print(f"The light acknowledged the clock command: {sent:%Y-%m-%d %H:%M:%S} (UTC{sent:%:z})")
    print("The clock of the light cannot be read, so the change is not verified.")


async def _run(args: argparse.Namespace) -> int:
    if args.command == "scan":
        devices = await discovery.scan(args.timeout)
        if not devices:
            print("No Bluetooth devices found.", file=sys.stderr)
            return 1
        for device, advertisement in devices:
            _print_device(device, advertisement)
        return 0

    found = await discovery.find_device(
        address=args.address, name=args.name, scan_time=args.timeout
    )
    if found is None:
        print("Device not found. Is it on, in range, and not connected to an app?", file=sys.stderr)
        return 1
    if args.command == "info":
        _print_services(await discovery.list_services(found))
    elif args.command == "status":
        _print_status(await client.read_status(found))
    elif args.command == "mode":
        _print_mode_change(await client.set_pro(found))
    else:
        _print_clock_sync(await client.sync_clock(found))
    return 0


class _PrivateFormatter(logging.Formatter):
    """Hide the address of the light, because users can share their logs.

    Errors and log messages from bleak can contain it, also with other separators.
    """

    def __init__(self, format_string: str, address: str) -> None:
        super().__init__(format_string)
        self._address = re.compile("[:_-]?".join(re.split("[:-]", address)), re.IGNORECASE)

    def format(self, record: logging.LogRecord) -> str:
        return self._address.sub("[address]", super().format(record))


def _monitor(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
    except ConfigError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    # systemd sets JOURNAL_STREAM. The journal adds its own time to each line.
    time = "" if "JOURNAL_STREAM" in os.environ else "%(asctime)s "
    handler = logging.StreamHandler()
    handler.setFormatter(_PrivateFormatter(f"{time}%(levelname)s %(message)s", config.address))
    # If BLEAK_LOGGING is set, bleak logs debug messages, which can contain other private data. The
    # level of the root logger does not stop messages from other loggers, so the handler needs one.
    handler.setLevel(logging.INFO)
    # Remove all other handlers, because they do not hide the address. bleak also adds its own.
    logging.getLogger("bleak").handlers.clear()
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    return 0 if asyncio.run(monitor.run(config, once=args.once)) else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return the exit code."""
    args = _build_parser().parse_args(argv)
    if args.command == "monitor":
        return _monitor(args)
    try:
        return asyncio.run(_run(args))
    except TimeoutError as error:
        print(f"Error: {str(error) or 'the Bluetooth connection timed out'}", file=sys.stderr)
    except (BleakError, ProtocolError) as error:
        print(f"Error: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1
