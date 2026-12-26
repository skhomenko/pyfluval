# pyfluval

A Python library and command line tool to control Fluval aquarium lights over Bluetooth Low Energy (BLE), without the official mobile app.

> **Status: early development.** pyfluval can find a light, list its GATT services, and read its mode. It cannot control the light yet.

## Why

After a power cut, a Fluval Plant 4.0 light can switch from PRO mode to MANUAL mode. It then stays in MANUAL mode until someone opens the mobile app and selects PRO again.

The main goal of pyfluval is to detect this and restore PRO mode automatically.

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

- `scan` runs for 30 seconds. `info` and `status` scan for up to 30 seconds and stop when they find the light. Use `--timeout SECONDS` to change this. If the light is not found, try again with `--timeout 60`.
- Close the Fluval app before you run `info` or `status`.
- `scan` and `info` do not write to the light. `status` writes a two-byte request that asks for the status. It does not change any setting.
- The `scan` output contains private data. Before you share it, remove the device names, addresses, service UUIDs and manufacturer data. On the Plant 4.0, the last two also contain digits that identify the light.

### macOS

- macOS does not show the Bluetooth address. Use the UUID from `pyfluval scan` with `--address`.
- Run the commands in Apple's Terminal, and allow Bluetooth access when macOS asks. macOS stops the command with exit code 134 if the terminal app does not declare Bluetooth use. Warp has this problem.

### Planned commands

This command does not exist yet:

```bash
pyfluval mode pro
```

## Roadmap

1. **Protocol discovery:** find the light, list its GATT services, and verify how to read and set the mode.
2. **Library and CLI:** a reusable async library and the commands above.
3. **Automated recovery:** a monitoring service that restores PRO mode after a power cut.
4. **Distribution:** installation docs, a `systemd` unit, and a PyPI release.

## Supported devices

The first target is the Fluval Plant 4.0. Reading the mode is tested on one light of this model. Control is not supported yet. The light accepts only one Bluetooth connection at a time, according to other projects, so the mobile app and pyfluval will have to take turns.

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
