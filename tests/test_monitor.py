import asyncio
import gc
import logging
import os
import signal
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, tzinfo
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError

from conftest import (
    CLOCK_COMMAND,
    DEVICE,
    FLUVAL_SERVICE,
    MANUAL_STATUS,
    MODE_ONLY_PRO,
    NOTIFY,
    PRO_COMMAND,
    PRO_STATUS,
    REQUEST,
    WRITE,
    FakeLight,
)
from pyfluval import cli, client, discovery, monitor
from pyfluval.config import Config

TORONTO = ZoneInfo("America/Toronto")
CONFIG = Config(address=DEVICE.address, time_zone=TORONTO)
LIMITS = [(monitor, "SCAN_LIMIT"), (client, "CONNECT_LIMIT")]


@pytest.fixture(autouse=True)
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.INFO)
    return caplog


@pytest.fixture
def set_time(light: FakeLight, monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Set the current time, and record when it is read."""

    def set_to(moment: datetime) -> None:
        class Now:
            def astimezone(self, time_zone: tzinfo) -> datetime:
                light.calls.append(("read the time",))
                return moment.astimezone(time_zone)

        monkeypatch.setattr(client, "datetime", MagicMock(now=Now))

    set_to(datetime(2026, 10, 7, 23, 42, 0, 999_999, UTC))  # 19:42:00 in Toronto
    return set_to


def stop() -> None:
    os.kill(os.getpid(), signal.SIGTERM)


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], list[float]]:
    """Replace the waits. Stop the monitor during the wait with the given number."""

    def stop_at(count: int) -> list[float]:
        delays: list[float] = []

        async def sleep(delay: float) -> None:
            delays.append(delay)
            if len(delays) == count:
                stop()
                await asyncio.Event().wait()

        monkeypatch.setattr(asyncio, "sleep", sleep)
        return delays

    return stop_at


def run_once(config: Config = CONFIG) -> bool:
    return asyncio.run(monitor.run(config, once=True))


@pytest.mark.usefixtures("set_time")
def test_already_pro_only_sets_the_clock(light: FakeLight, log: pytest.LogCaptureFixture) -> None:
    assert run_once()
    assert light.calls == [
        ("connect",),
        ("subscribe", FLUVAL_SERVICE, NOTIFY),
        ("write", FLUVAL_SERVICE, WRITE, REQUEST, True),
        ("read the time",),
        ("write", FLUVAL_SERVICE, WRITE, CLOCK_COMMAND, True),
        ("disconnect",),
    ]
    assert log.messages[1:] == [
        "event=mode_read mode='PRO'",
        "event=clock_sent time=2026-10-07T19:42:00-04:00",
        "event=cycle_succeeded",
    ]


@pytest.mark.usefixtures("set_time")
def test_manual_is_restored_in_the_same_connection(
    light: FakeLight, log: pytest.LogCaptureFixture
) -> None:
    light.replies = [[MANUAL_STATUS], [MODE_ONLY_PRO], [PRO_STATUS]]
    assert run_once()
    assert light.writes == [REQUEST, PRO_COMMAND, REQUEST, CLOCK_COMMAND]
    assert [call[0] for call in light.calls].count("connect") == 1
    assert log.messages[1:5] == [
        "event=mode_read mode='MANUAL'",
        "event=pro_sent",
        "event=pro_confirmed",
        "event=clock_sent time=2026-10-07T19:42:00-04:00",
    ]


@pytest.mark.usefixtures("set_time")
def test_restore_disabled_still_sets_the_clock(light: FakeLight) -> None:
    light.reply = [MANUAL_STATUS]
    assert run_once(Config(address=DEVICE.address, time_zone=TORONTO, restore_pro=False))
    assert light.writes == [REQUEST, CLOCK_COMMAND]


def test_failed_restore_sends_the_command_once(
    light: FakeLight, log: pytest.LogCaptureFixture
) -> None:
    light.reply = [MANUAL_STATUS]
    assert not run_once()
    assert light.writes == [REQUEST, PRO_COMMAND, REQUEST]
    assert "did not change to PRO mode" in log.text


@pytest.mark.parametrize(
    ("moment", "local"),
    [
        # Summer time starts on 2026-03-08 and ends on 2026-11-01 in Toronto.
        (datetime(2026, 3, 8, 6, 59, 59, tzinfo=UTC), "cd 1a 03 08 07 01 3b 3b"),
        (datetime(2026, 3, 8, 7, 0, 0, tzinfo=UTC), "cd 1a 03 08 07 03 00 00"),
        (datetime(2026, 11, 1, 5, 59, 59, tzinfo=UTC), "cd 1a 0b 01 07 01 3b 3b"),
        (datetime(2026, 11, 1, 6, 0, 0, tzinfo=UTC), "cd 1a 0b 01 07 01 00 00"),
    ],
)
def test_clock_follows_summer_time(
    light: FakeLight, set_time: Callable[[datetime], None], moment: datetime, local: str
) -> None:
    set_time(moment)
    assert run_once()
    assert light.writes[-1] == bytes.fromhex(local)


def test_missing_light_is_retried_with_a_limited_delay(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    waits: Callable[[int], list[float]],
    log: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(discovery, "find_device", AsyncMock(return_value=None))
    delays = waits(7)
    assert asyncio.run(monitor.run(CONFIG))
    assert delays == [30, 60, 120, 240, 480, 600, 600]
    assert light.calls == []
    assert log.messages[1:3] == ["event=light_not_found", "event=waiting next_attempt_seconds=30"]
    assert log.messages[-1] == "event=stopped"
    assert all(record.exc_info is None for record in log.records)


def test_success_resets_the_retry_delay(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, waits: Callable[[int], list[float]]
) -> None:
    found = [None, None, DEVICE, None, None]
    find = AsyncMock(side_effect=found)
    monkeypatch.setattr(discovery, "find_device", find)
    delays = waits(len(found))
    assert asyncio.run(monitor.run(CONFIG))
    assert delays == [30, 60, 3600, 30, 60]
    find.assert_awaited_with(address=DEVICE.address)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError(), "the Bluetooth connection timed out"),
        (BleakError("failed"), "failed"),
        (BleakError(), "BleakError"),
        (FileNotFoundError(2, "No such file"), "No such file"),
    ],
)
def test_connection_failure_is_logged_without_a_traceback(
    light: FakeLight, log: pytest.LogCaptureFixture, error: Exception, reason: str
) -> None:
    light.connect_error = error
    assert not run_once()
    assert log.records[-1].levelno == logging.WARNING
    assert reason in log.messages[-1]
    assert log.records[-1].exc_info is None


def test_unexpected_error_is_logged_and_retried(
    light: FakeLight, waits: Callable[[int], list[float]], log: pytest.LogCaptureFixture
) -> None:
    light.connect_error = RuntimeError("bug")
    delays = waits(2)
    assert asyncio.run(monitor.run(CONFIG))
    assert delays == [30, 60]
    assert "RuntimeError: bug" in log.text


def test_scan_has_a_time_limit(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    async def hang(**_: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(discovery, "find_device", hang)
    monkeypatch.setattr(monitor, "SCAN_LIMIT", 0.01)
    assert not run_once()
    assert "timed out" in log.text


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_signal_stops_a_scan(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, number: signal.Signals
) -> None:
    async def scan(**_: object) -> None:
        # The second signal must not have an effect.
        os.kill(os.getpid(), number)
        os.kill(os.getpid(), number)
        await asyncio.Event().wait()

    monkeypatch.setattr(discovery, "find_device", scan)
    assert asyncio.run(monitor.run(CONFIG))
    assert light.calls == []


def test_signal_stops_the_monitor_if_the_cleanup_fails(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    waits: Callable[[int], list[float]],
    log: pytest.LogCaptureFixture,
) -> None:
    scans = 0

    async def scan(**_: object) -> None:
        nonlocal scans
        scans += 1
        if scans > 1:
            raise SystemExit("The monitor did not stop")
        stop()
        try:
            await asyncio.Event().wait()
        finally:
            raise BleakError("cannot stop the scan")

    monkeypatch.setattr(discovery, "find_device", scan)
    delays = waits(0)
    assert asyncio.run(monitor.run(CONFIG))
    assert scans == 1
    assert delays == []
    assert log.messages[-1] == "event=stopped"


@pytest.fixture
def macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "_STAYS_CONNECTED_AFTER_FAILED_SETUP", True, raising=False)


def run_with_limit(*, once: bool) -> bool:
    """Run the monitor. Fail instead of waiting forever if it does not stop."""

    async def run() -> bool:
        limit = asyncio.timeout(2)
        try:
            async with limit:
                return await monitor.run(CONFIG, once=once)
        finally:
            assert not limit.expired(), "The monitor did not stop"

    return asyncio.run(run())


@pytest.mark.parametrize("disconnect", ["works", "fails", "hangs"])
def test_time_limit_during_an_exchange_disconnects(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    log: pytest.LogCaptureFixture,
    disconnect: str,
) -> None:
    light.write_hangs = True
    light.disconnect_error = BleakError("cleanup failed") if disconnect == "fails" else None
    light.disconnect_hangs = disconnect == "hangs"
    monkeypatch.setattr(client, "DISCONNECT_LIMIT", 0.01)
    monkeypatch.setattr(client, "repair", partial(client.repair, response_time=0.01))
    assert not run_with_limit(once=True)
    assert light.calls[-1] == ("disconnect",)
    assert "timed out after 0.01 seconds" in log.messages[-1]


def test_disconnect_error_does_not_hide_the_original_error(
    light: FakeLight, log: pytest.LogCaptureFixture
) -> None:
    light.reply = [b"\xd3\x00"]
    light.disconnect_error = BleakError("cleanup failed")
    assert not run_once()
    assert log.messages[-2] == "event=disconnect_failed reason='cleanup failed'"
    assert "Expected a status message" in log.messages[-1]


@pytest.mark.usefixtures("set_time")
def test_disconnect_error_after_a_complete_exchange_is_only_a_warning(
    light: FakeLight, log: pytest.LogCaptureFixture
) -> None:
    light.disconnect_error = BleakError("cleanup failed")
    assert run_once()
    assert light.writes == [REQUEST, CLOCK_COMMAND]
    assert log.messages[-2] == "event=disconnect_failed reason='cleanup failed'"


@pytest.mark.usefixtures("set_time")
@pytest.mark.parametrize("once", [True, False])
def test_signal_during_the_disconnection_keeps_the_success(
    light: FakeLight, log: pytest.LogCaptureFixture, once: bool
) -> None:
    light.on_disconnect = stop
    light.disconnect_time = 0.02
    assert run_with_limit(once=once)
    assert not light.is_connected
    assert light.writes == [REQUEST, CLOCK_COMMAND]
    assert log.messages[-2:] == ["event=cycle_succeeded", "event=stopped"]


def test_signal_during_the_disconnection_keeps_the_error(
    light: FakeLight, log: pytest.LogCaptureFixture
) -> None:
    light.reply = [b"\xd3\x00"]
    light.on_disconnect = stop
    light.disconnect_time = 0.02
    assert not run_with_limit(once=True)
    assert not light.is_connected
    assert "Expected a status message" in log.text
    assert log.messages[-1] == "event=stopped"


@pytest.mark.usefixtures("set_time")
@pytest.mark.parametrize("complete", [True, False])
def test_slow_disconnection_does_not_change_the_result(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    log: pytest.LogCaptureFixture,
    complete: bool,
) -> None:
    for module, name in LIMITS:
        monkeypatch.setattr(module, name, 0.05)
    light.disconnect_time = 0.1
    if not complete:
        light.reply = [b"\xd3\x00"]
    assert run_once() == complete
    assert not light.is_connected
    assert ("event=cycle_succeeded" if complete else "Expected a status") in log.messages[-1]


def test_stopped_monitor_does_not_cancel_its_caller(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scan(**_: object) -> None:
        stop()
        await asyncio.Event().wait()

    async def run() -> None:
        task = asyncio.current_task()
        assert task is not None
        assert await monitor.run(CONFIG)
        assert task.cancelling() == 0
        await asyncio.sleep(0.05)

    monkeypatch.setattr(discovery, "find_device", scan)
    monkeypatch.setattr(monitor, "CLEANUP_LIMIT", 0.01)
    asyncio.run(run())


@pytest.mark.parametrize("with_signal", [False, True])
@pytest.mark.parametrize("once", [False, True])
def test_caller_can_cancel_the_monitor_during_the_disconnection(
    light: FakeLight, once: bool, with_signal: bool
) -> None:
    async def run() -> None:
        task = asyncio.create_task(monitor.run(CONFIG, once=once))

        def cancel() -> None:
            if with_signal:
                stop()
                # The signal handler runs in the event loop, so let it run first.
                asyncio.get_running_loop().call_later(0.01, task.cancel)
            else:
                task.cancel()

        light.on_disconnect = cancel
        light.disconnect_time = 0.05
        done, _ = await asyncio.wait({task}, timeout=2)
        assert done
        assert task.cancelled()

    asyncio.run(run())
    assert not light.is_connected
    assert [call[0] for call in light.calls].count("connect") == 1


def test_timeout_of_the_caller_during_the_disconnection_is_raised(light: FakeLight) -> None:
    async def run() -> None:
        light.disconnect_time = 0.05
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.02):
                await client.repair(DEVICE, TORONTO)

    asyncio.run(run())
    assert not light.is_connected


def test_late_disconnection_error_is_retrieved(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    problems: list[dict[str, object]] = []

    async def disconnect() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.02)
            raise BleakError("late failure")

    async def run() -> None:
        asyncio.get_running_loop().set_exception_handler(lambda _, info: problems.append(info))
        await client.repair(DEVICE, TORONTO)
        gc.collect()  # The task must survive without a reference from the caller.
        await asyncio.sleep(0.05)
        gc.collect()

    monkeypatch.setattr(light, "disconnect", disconnect)
    monkeypatch.setattr(client, "DISCONNECT_LIMIT", 0.01)
    asyncio.run(run())
    assert problems == []
    assert "late failure" in log.messages[-1]
    assert not client._late_disconnections


@pytest.mark.parametrize("stopped", [False, True])
def test_cleanup_that_hangs_in_the_scan_is_interrupted(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, stopped: bool
) -> None:
    async def scan(**_: object) -> None:
        if stopped:
            stop()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.Event().wait()

    monkeypatch.setattr(discovery, "find_device", scan)
    monkeypatch.setattr(monitor, "CLEANUP_LIMIT", 0.01, raising=False)
    if not stopped:
        monkeypatch.setattr(monitor, "SCAN_LIMIT", 0.01)
    assert run_with_limit(once=not stopped) == stopped


@pytest.mark.parametrize("stopped", [False, True])
def test_cleanup_that_hangs_in_the_connection_setup_is_interrupted(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, stopped: bool
) -> None:
    async def connect() -> None:
        if stopped:
            stop()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.Event().wait()

    monkeypatch.setattr(light, "connect", connect)
    monkeypatch.setattr(monitor, "CLEANUP_LIMIT", 0.01)
    if not stopped:
        monkeypatch.setattr(client, "CONNECT_LIMIT", 0.01)
        monkeypatch.setattr(client, "CONNECT_CLEANUP_LIMIT", 0.01)
    assert run_with_limit(once=not stopped) == stopped


def test_failed_setup_is_left_to_bleak_on_linux(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "_STAYS_CONNECTED_AFTER_FAILED_SETUP", False, raising=False)
    light.setup_error = BleakError("no services")
    assert not run_once()
    assert light.calls == [("connect",)]


@pytest.mark.usefixtures("macos")
@pytest.mark.parametrize("cleanup", ["works", "fails", "hangs"])
def test_time_limit_during_the_connection_setup_disconnects(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    log: pytest.LogCaptureFixture,
    cleanup: str,
) -> None:
    light.setup_hangs = True
    light.disconnect_error = BleakError("cleanup failed") if cleanup == "fails" else None
    light.disconnect_hangs = cleanup == "hangs"
    monkeypatch.setattr(client, "DISCONNECT_LIMIT", 0.01)
    monkeypatch.setattr(client, "CONNECT_LIMIT", 0.01)
    assert not run_once()
    assert light.calls == [("connect",), ("disconnect",)]
    # The cleanup must not hide the original error.
    assert log.messages[-1] == "event=cycle_failed reason='the Bluetooth connection timed out'"


@pytest.mark.usefixtures("macos")
def test_failed_connection_setup_disconnects(
    light: FakeLight, log: pytest.LogCaptureFixture
) -> None:
    light.setup_error = BleakError("no services")
    light.disconnect_error = BleakError("cleanup failed")
    assert not run_once()
    assert light.calls == [("connect",), ("disconnect",)]
    assert log.messages[-1] == "event=cycle_failed reason='no services'"


def test_failed_connection_needs_no_cleanup(light: FakeLight) -> None:
    light.connect_error = TimeoutError()
    assert not run_once()
    assert light.calls == []


@pytest.mark.usefixtures("macos")
def test_signal_during_the_connection_setup_disconnects(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    async def find(**_: object) -> object:
        asyncio.get_running_loop().call_later(0.01, stop)
        return DEVICE

    monkeypatch.setattr(discovery, "find_device", find)
    light.setup_hangs = True
    assert asyncio.run(monitor.run(CONFIG))
    assert light.calls == [("connect",), ("disconnect",)]
    assert log.messages[-1] == "event=stopped"


def test_signal_during_an_exchange_closes_the_connection(
    light: FakeLight, monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    write = light.write_gatt_char

    async def write_and_stop(*args: object, **kwargs: object) -> None:
        stop()
        await write(*args, **kwargs)  # type: ignore[arg-type]

    light.write_hangs = True
    monkeypatch.setattr(light, "write_gatt_char", write_and_stop)
    assert not run_once()  # The cycle is not complete.
    assert light.writes == [REQUEST]
    assert light.calls[-1] == ("disconnect",)
    assert log.messages[-1] == "event=stopped"


@pytest.fixture
def other_handlers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Iterator[None]:
    """Use handlers that do not hide the address, and restore the logging setup after the test.

    bleak adds such a handler to its own logger and logs at DEBUG level if BLEAK_LOGGING is set.
    ``capsys`` must start first, so that it also captures the output of these handlers.
    """
    root = logging.getLogger()
    level = root.level
    for logger in (root, logging.getLogger("bleak")):
        monkeypatch.setattr(logger, "handlers", [logging.StreamHandler()])
    bleak = logging.getLogger("bleak")
    bleak_level = bleak.level
    bleak.setLevel(logging.DEBUG)
    yield
    bleak.setLevel(bleak_level)
    root.setLevel(level)


@pytest.mark.usefixtures("other_handlers")
@pytest.mark.parametrize(("found", "code"), [(DEVICE, 0), (None, 1)])
def test_monitor_once_command(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    found: object,
    code: int,
) -> None:
    monkeypatch.setattr(discovery, "find_device", AsyncMock(return_value=found))
    path = tmp_path / "pyfluval.toml"
    path.write_text('address = "AA:BB:CC:DD:EE:FF"\ntime_zone = "America/Toronto"\n')
    assert cli.main(["monitor", "--config", str(path), "--once"]) == code
    assert len(light.writes) == (2 if found else 0)


@pytest.mark.parametrize(
    ("address", "variants"),
    [
        ("AA:BB:CC:DD:EE:FF", ["AA:BB:CC:DD:EE:FF", "dev_AA_BB_CC_DD_EE_FF", "aabbccddeeff"]),
        (
            "00000000-1111-2222-3333-44444444ABCD",
            ["00000000-1111-2222-3333-44444444ABCD", "00000000-1111-2222-3333-44444444abcd"],
        ),
    ],
)
@pytest.mark.usefixtures("other_handlers")
@pytest.mark.parametrize("error", [BleakError, RuntimeError])  # RuntimeError logs a traceback.
def test_monitor_log_hides_the_address(
    light: FakeLight,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    address: str,
    variants: list[str],
    error: type[Exception],
) -> None:
    path = tmp_path / "pyfluval.toml"
    path.write_text(f'address = "{address}"\ntime_zone = "America/Toronto"\n')
    message = f"device {' '.join(variants)} not found"

    async def connect() -> None:
        logger = logging.getLogger("bleak.backends")
        logger.debug("cached device 11:22:33:44:55:66")
        logger.warning("bleak: %s", message)
        raise error(message)

    monkeypatch.setattr(light, "connect", connect)
    assert cli.main(["monitor", "--config", str(path), "--once"]) == 1
    output = capsys.readouterr().err
    assert "event=cycle_failed" in output
    assert "not found" in output
    assert "[address]" in output
    assert output.count("bleak: ") == 1
    assert "cached device" not in output  # Debug messages can contain other addresses.
    for variant in variants:
        assert variant.removeprefix("dev_") not in output
