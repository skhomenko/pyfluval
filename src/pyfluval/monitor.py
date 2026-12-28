"""Keep a light in PRO mode with the correct clock."""

import asyncio
import logging
import signal

from bleak.exc import BleakError

from pyfluval import client, discovery
from pyfluval.config import Config
from pyfluval.protocol import ProtocolError

# The scan stops after 30 seconds, but bleak has no limit for starting and stopping it. The other
# steps have their limits in the client, so that no limit here can interrupt the disconnection.
SCAN_LIMIT = 60.0

# After the scan limit or a signal, bleak cleans up. If this takes longer, a second cancellation
# interrupts it. The disconnection has its own limit and is never interrupted.
CLEANUP_LIMIT = 20.0

_logger = logging.getLogger(__name__)


async def _run_cycle(config: Config) -> bool:
    """Find the light and repair it once. Log a failure and return whether the cycle succeeded.

    A cancellation after the repair does not change the result, so this returns normally. Only
    ``run`` may use this, because it checks for a cancellation by its caller.
    """
    repaired = False

    def on_repaired() -> None:
        nonlocal repaired
        repaired = True

    try:
        async with asyncio.timeout(SCAN_LIMIT + CLEANUP_LIMIT), asyncio.timeout(SCAN_LIMIT):
            device = await discovery.find_device(address=config.address)
        if device is None:
            _logger.warning("event=light_not_found")
            return False
        await client.repair(
            device, config.time_zone, restore_pro=config.restore_pro, on_repaired=on_repaired
        )
    except asyncio.CancelledError:
        if not repaired:
            raise
    except (BleakError, ProtocolError, OSError) as error:  # TimeoutError is an OSError.
        reason = str(error)
        if not reason:
            timed_out = isinstance(error, TimeoutError)
            reason = "the Bluetooth connection timed out" if timed_out else type(error).__name__
        _logger.warning("event=cycle_failed reason=%r", reason)
        return False
    except Exception:
        # Not expected, so log the traceback. The light still needs the next attempt.
        _logger.exception("event=cycle_failed reason='unexpected error'")
        return False
    _logger.info("event=cycle_succeeded")
    return True


async def _run_cycles(config: Config) -> None:
    task = asyncio.current_task()
    assert task is not None
    retry_delay = config.retry_delay
    while True:
        succeeded = await _run_cycle(config)
        # A cycle can end normally after a cancellation: with a success if only the disconnection
        # was left, or with a failure if an error during the cleanup replaced the cancellation.
        if task.cancelling():
            raise asyncio.CancelledError
        if succeeded:
            delay = config.interval
            retry_delay = config.retry_delay
        else:
            delay = retry_delay
            retry_delay = min(2 * retry_delay, config.retry_limit)
        _logger.info("event=waiting next_attempt_seconds=%d", delay)
        await asyncio.sleep(delay)


async def run(config: Config, *, once: bool = False) -> bool:
    """Repair the light now and then at each interval, until SIGTERM or SIGINT.

    With ``once``, run one cycle and return whether it succeeded. Without it, return ``True``
    after a signal. A signal also stops a scan, a wait, or an exchange with the light, and the
    connection is closed first. This must run in the main thread.

    If the caller cancels this, it closes the connection and raises ``CancelledError``, also if a
    signal arrived or the cycle succeeded.
    """
    caller = asyncio.current_task()
    assert caller is not None
    earlier_cancellations = caller.cancelling()
    stopping = False

    def stop() -> None:
        # Ignore more signals. The first one already stops the monitor.
        nonlocal stopping
        if not stopping:
            stopping = True
            work.cancel()
            loop.call_later(CLEANUP_LIMIT, work.cancel)  # No effect if the task is done.

    _logger.info(
        "event=started time_zone=%s interval_seconds=%d restore_pro=%s",
        config.time_zone,
        config.interval,
        str(config.restore_pro).lower(),
    )
    loop = asyncio.get_running_loop()
    # A signal cancels only this task, and not the task of the caller.
    work: asyncio.Task[bool | None] = asyncio.create_task(
        _run_cycle(config) if once else _run_cycles(config)
    )
    signals = (signal.SIGTERM, signal.SIGINT)
    for number in signals:
        loop.add_signal_handler(number, stop)
    try:
        succeeded = bool(await work)
    except asyncio.CancelledError:
        if not stopping:
            raise
        succeeded = not once  # The check below finds a cancellation by the caller.
    finally:
        for number in signals:
            loop.remove_signal_handler(number)
    if caller.cancelling() > earlier_cancellations:
        raise asyncio.CancelledError
    if stopping:
        _logger.info("event=stopped")
    return succeeded
