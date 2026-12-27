# Contributing

## Setup

Install [uv](https://docs.astral.sh/uv/), then run:

```bash
uv sync
```

## Checks

CI runs these commands. Run them before you open a pull request:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

To fix lint and format problems automatically:

```bash
uv run ruff check --fix .
uv run ruff format .
```

## Hardware tests

Tests that need a real light use the `hardware` marker:

```python
@pytest.mark.hardware
```

They do not run by default, and never in CI. To run them:

```bash
PYFLUVAL_TEST_NAME=Plant4.0_XXXXXX uv run pytest -m hardware
```

Replace the placeholder with the full name of your light. Without this variable, the tests are skipped.

Each test that can change the light needs a second variable, so that it does not run by accident.

This test sets PRO mode if needed and leaves the light in PRO mode. To test the change, set MANUAL in the app first:

```bash
PYFLUVAL_TEST_NAME=Plant4.0_XXXXXX PYFLUVAL_TEST_SET_PRO=1 uv run pytest -m hardware
```

This test sets the clock of the light to the local time of the computer, and does not change the mode. The computer must use the time zone of the light:

```bash
PYFLUVAL_TEST_NAME=Plant4.0_XXXXXX PYFLUVAL_TEST_SYNC_CLOCK=1 uv run pytest -m hardware
```

Rules for hardware tests:

- Do not change the schedule, intensity or colour settings.
- State clearly in the test when it writes to the light.
- A test that changes the light needs its own environment variable. State clearly in which mode the test leaves the light.
- Close the Fluval app first. The light is reported to accept only one connection.

## Protocol changes

- Do not add a control command until it is verified on real hardware.
- Record the result in [docs/protocol.md](docs/protocol.md), with the light model and firmware version.
- Respect the licenses of other projects. Do not copy their code without the required notices.

## Private data

Do not commit Bluetooth addresses, full device names, or raw captures. The default device name can contain part of the address. Use placeholders such as `AA:BB:CC:DD:EE:FF` and `Plant4.0_XXXXXX`.
