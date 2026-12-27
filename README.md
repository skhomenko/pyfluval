# pyfluval

A Python library and command line tool to control Fluval aquarium lights over Bluetooth Low Energy (BLE), without the official mobile app.

> **Status: early development.** pyfluval can find a light, list its GATT services, read its mode, set PRO mode, and set its clock. `pyfluval monitor` does the repair after a power cut automatically while it runs. A `systemd` unit that starts it at boot does not exist yet.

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

### Monitor

`pyfluval monitor` runs until you stop it, and keeps the light in PRO mode with the correct clock. Copy [pyfluval.example.toml](pyfluval.example.toml) to `pyfluval.toml` and set the address and the time zone of your light. Then run:

```bash
uv run pyfluval monitor --config pyfluval.toml
```

To run one cycle and exit, add `--once`. The exit code is 0 if the cycle succeeded, 1 if it failed, and 2 if the configuration is not valid.

| Setting | Default | Meaning |
| --- | --- | --- |
| `address` | Required | Bluetooth address, or the UUID on macOS. A name is not accepted, because another device can use the same name. |
| `time_zone` | Required | Time zone of the light, such as `America/Toronto`. The monitor does not use the time zone of the computer. |
| `interval` | `3600` | Seconds between a successful cycle and the next one, at least 60. |
| `restore_pro` | `true` | Set PRO mode if the light is in another mode. |
| `retry_delay` | `30` | Seconds before the first retry after a failure. The delay doubles after each failure in a row. |
| `retry_limit` | `600` | Longest delay before a retry, in seconds. |

- The first cycle starts immediately. Each cycle connects, sets PRO mode if needed, sets the clock, and disconnects.
- **Recovery time:** the monitor cannot detect a wrong clock. If the power cut ends before the next cycle, the light can be wrong for up to one `interval`. If a cycle failed during the power cut, the next attempt comes after `retry_limit` at the latest, plus the time to find the light.
- **Manual changes:** with `restore_pro = true`, the monitor also reverses MANUAL or AUTO mode that you selected on purpose, in the app or with the power button. Set it to `false` to keep your selection. The monitor then only sets the clock.
- **Fluval app:** the monitor cannot find the light while the app is connected to it. It tries again later.
- **Time:** the clock of the computer must be correct. Summer time changes are applied at the next cycle.
- **Time zone data:** this comes from the operating system. On Linux, it is in the `tzdata` package.
- **Log:** the monitor writes `event=...` lines to standard error, and stops cleanly on SIGTERM and Ctrl+C. Error messages can contain the Bluetooth address, so check the log before you share it.

### Time zone

This section is about `clock sync`. The monitor uses its own `time_zone` setting.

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
