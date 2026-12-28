# Architecture

This document describes the planned structure. Each module is added only when its phase starts.

## Planned structure

```text
src/pyfluval/
  protocol.py    Encode and decode messages. No Bluetooth code.
  client.py      Connect to a light and exchange messages, using bleak.
  discovery.py   Find lights and list GATT services.
  cli.py         Command line interface.
  config.py      Load and validate settings.
  monitor.py     Recovery loop: restore PRO and set the clock.
tests/           Unit tests, plus tests with the "hardware" marker.
docs/            Architecture and protocol notes.
systemd/         Service unit for Linux (Phase 4).
```

## Decisions

| Decision | Reason |
| --- | --- |
| The library is async | `bleak` is async. The CLI starts the event loop. |
| `protocol.py` has no Bluetooth code | Encoding and decoding can be tested without a device or mocks. |
| The monitor is part of the CLI | One package and one entry point are enough. `systemd` starts the command. |
| Python 3.12 or later | It is a modern baseline that the target server can meet. CI tests each supported version. |
| Standard library for CLI, config and logging | `argparse`, `tomllib` and `logging` cover the needs without more dependencies. |
| `clock sync` uses the local time of the computer | The clock command has no time zone, and Python uses the system time zone or `TZ`. A separate time zone setting is not needed. |
| The monitor has a required `time_zone` setting | Servers often use UTC. The user does not have to change the time zone of the server. |
| The monitor log hides the address of the light | Users can share their logs, and errors from `bleak` can contain the address. The log shows `[address]` instead. |
| Time zone data comes from the operating system | macOS includes it, and Linux has it in the `tzdata` package. If a zone is missing, the monitor reports this and does not start. The `tzdata` package from PyPI is not needed. |
| `bleak` is the only runtime dependency | The status uses only a few CBOR types. A small decoder in `protocol.py` covers them and reports any other type as an error. A CBOR library is not needed. |

## Device identification

The user selects the light in the configuration. No address is stored in the code.

- Linux uses the Bluetooth address.
- macOS does not show the real address. `bleak` returns a system-generated UUID instead.
- For this reason, the commands support selection by address or UUID, and also by device name.
- The monitor accepts only an address or UUID. It writes to the light without a user present, and a second light with the same name could receive the commands. An address prevents this mistake, but it does not prove the identity of the device.

## Monitor behavior

The monitor runs the first cycle when it starts, so a start at boot also repairs the light after a power cut that stopped the server. One cycle has these steps:

1. Find the light by address.
2. Connect and read the mode.
3. If the mode is not PRO and `restore_pro` is true, write the PRO command once, then read the mode again to confirm.
4. Set the clock to the current time in the configured time zone.
5. Disconnect, so that the mobile app can connect.

All steps after the scan use one connection, because connecting often fails on a weak signal. The scan, the connection, the exchange and the disconnection each have their own time limit, so that a Bluetooth problem cannot block the monitor. No other limit interrupts the disconnection.

After a success, the monitor waits for `interval` (default: 1 hour). After a failure, it waits for `retry_delay` (30 seconds) and doubles the delay after each failure in a row, up to `retry_limit` (10 minutes). A success resets the delay. An unavailable light is a normal failure: the monitor logs a warning and continues.

SIGTERM and SIGINT stop the monitor during a scan, an exchange or a wait. It closes the connection first. A signal during the disconnection does not change the result of the exchange. If the cleanup hangs, the monitor waits for it for up to about 35 seconds. The process can need longer to exit, because `asyncio.run()` then cancels the remaining tasks and waits for them without a limit. The `systemd` unit must therefore allow more than 35 seconds, and must stop the process by force after that.

If the disconnection takes longer than 15 seconds, the monitor logs a warning and continues. It is then unknown whether the light is still connected. If it is, the mobile app cannot connect.

**Known limitation on macOS:** if the time limit of the connection ends while `bleak` is still connecting, `bleak` does not cancel the connection request. The light can then stay connected until the monitor stops. This is unlikely, because `bleak` has its own shorter limit for the connection. It must be fixed in `bleak`.

**Why the clock is set in each cycle:** the light can lose the correct time in a power cut and stay in PRO mode (see [protocol.md](protocol.md)). The status does not show the clock, so the monitor cannot detect this. A short power cut between two cycles is also not visible. `interval` is therefore the longest normal time until the light is repaired.

**Why PRO is always restored by default:** the monitor cannot tell why the light is in MANUAL mode. One press of the power button also selects MANUAL. A user who wants to keep another mode sets `restore_pro` to false.

## Open questions

- The clock of the server must be correct before the first cycle after a boot. The `systemd` unit must wait for time synchronization, or the monitor can send a wrong time and correct it only after one interval.
- How often can the monitor connect without disturbing use of the mobile app?

Protocol questions are in [protocol.md](protocol.md).
