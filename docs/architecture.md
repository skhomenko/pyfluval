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
  monitor.py     Recovery service: check the mode and restore PRO.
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
| `bleak` is the only runtime dependency | The status uses only a few CBOR types. A small decoder in `protocol.py` covers them and reports any other type as an error. A CBOR library is not needed. |

## Device identification

The user selects the light in the configuration. No address is stored in the code.

- Linux uses the Bluetooth address.
- macOS does not show the real address. `bleak` returns a system-generated UUID instead.
- For this reason, pyfluval must support selection by address or UUID, and also by device name.

## Monitor behavior

1. Wait until the light is available.
2. Connect and read the mode.
3. If the mode is not PRO, write the PRO command once, then read the mode again to confirm.
4. Disconnect, so that the mobile app can connect.
5. Wait for the configured interval. After an error, wait longer before each new attempt, up to a limit.

If the mode is already PRO, the monitor sends no control command.

## Open questions

- How does the monitor tell a power cut from a user who selected MANUAL on purpose? Should it restore PRO in both cases?
- How often can the monitor connect without disturbing use of the mobile app?

Protocol questions are in [protocol.md](protocol.md).
