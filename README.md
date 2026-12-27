# pyfluval

A Python library and command line tool to control Fluval aquarium lights over Bluetooth Low Energy (BLE), without the official mobile app.

> **Status: early development.** pyfluval can find a light, list its GATT services, read its mode, set PRO mode, and set its clock. You must run the commands yourself: the automatic recovery after a power cut does not exist yet.

## Why

After a power cut, a Fluval Plant 4.0 light can switch from PRO mode to MANUAL mode. It then stays in MANUAL mode until someone opens the mobile app and selects PRO again.

Tests on one light also showed that the light loses the correct time in a power cut. PRO mode follows a schedule, so the light then runs at the wrong time, even in PRO mode.

The main goal of pyfluval is to repair this automatically.

## Usage

pyfluval is not on PyPI yet. Follow the steps in [Development](#development), then run the commands with `uv run`.

List the Bluetooth devices in range:

```bash
uv run pyfluval scan
```

Connect to a light and list its GATT services. Select the light by its full name or by its address:

```bash
uv run pyfluval info --name Plant4.0_XXXXXX
uv run pyfluval info --address AA:BB:CC:DD:EE:FF
```

Show the current mode of a light (MANUAL, AUTO or PRO):

```bash
uv run pyfluval status --name Plant4.0_XXXXXX
```

Set PRO mode:

```bash
uv run pyfluval mode pro --name Plant4.0_XXXXXX
```

Set the clock of the light to the local time of this computer:

```bash
uv run pyfluval clock sync --name Plant4.0_XXXXXX
```

- `scan` runs for 30 seconds. The other commands scan for up to 30 seconds and stop when they find the light. Use `--timeout SECONDS` to change this. If the light is not found, try again with `--timeout 60`.
- Close the Fluval app before you run `info`, `status`, `mode pro` or `clock sync`.
- `scan` and `info` do not write to the light. `status` writes a two-byte request that asks for the status. It does not change any setting.
- `mode pro` first reads the mode. If it is not PRO, the command writes the PRO command once and reads the mode again to confirm the change. If this fails, it prints an error and returns a non-zero exit code. It does not change the schedule or the clock.
- `clock sync` writes the clock command once and prints the local time that it sent. It also prints the UTC offset of the computer, so that you can check the time zone. The offset is not sent to the light. The clock of the light cannot be read, so the command can only report that the light acknowledged the write, not that the clock changed. It does not change the mode or the schedule.
- `--name` selects the first device with that name. If another device in range could use the same name, use `--address`.
- The `scan` output contains private data. Before you share it, remove the device names, addresses, service UUIDs and manufacturer data. On the Plant 4.0, the last two also contain digits that identify the light.

### Time zone

The light has no time zone. `clock sync` sends the local time of the computer, so the computer must use the time zone of the light. Servers often use UTC. On Linux, check the time zone with `timedatectl`. To use another time zone for one command, set `TZ`:

```bash
TZ=Europe/Berlin uv run pyfluval clock sync --name Plant4.0_XXXXXX
```

Run `clock sync` again after each change to or from summer time.

### macOS

- macOS does not show the Bluetooth address. Use the UUID from `pyfluval scan` with `--address`.
- Run the commands in Apple's Terminal, and allow Bluetooth access when macOS asks. macOS stops the command with exit code 134 if the terminal app does not declare Bluetooth use. Warp has this problem.

## Roadmap

1. **Protocol discovery:** find the light, list its GATT services, and verify how to read and set the mode.
2. **Library and CLI:** a reusable async library and the commands above.
3. **Automated recovery:** a monitoring service that repairs the light after a power cut.
4. **Distribution:** installation docs, a `systemd` unit, and a PyPI release.

## Supported devices

The first target is the Fluval Plant 4.0. Reading the mode, setting PRO mode and setting the clock are tested on one light of this model. The light accepts only one Bluetooth connection at a time, according to other projects, so the mobile app and pyfluval will have to take turns.

## Development

You need [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/skhomenko/pyfluval.git
cd pyfluval
uv sync
uv run pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for all checks and the hardware test rules.

## Documentation

- [Architecture](docs/architecture.md): planned structure and design decisions
- [Protocol](docs/protocol.md): what is reported, what is verified, and the discovery plan

## Disclaimer

This is an independent project. It is not affiliated with or endorsed by Fluval or Rolf C. Hagen Inc. "Fluval" is a trademark of its owner. Use this software at your own risk.

## License

[MIT](LICENSE)
