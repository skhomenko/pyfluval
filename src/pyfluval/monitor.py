"""Keep a light in PRO mode with the correct clock."""

import asyncio
import logging
import signal

from bleak.exc import BleakError

from pyfluval import client, discovery
from pyfluval.config import Config
from pyfluval.protocol import ProtocolError

# Each step of a cycle has its own shorter limit. This one covers the cleanup in bleak, which has
# no limit in some cases, so that a Bluetooth problem cannot block the monitor.
CYCLE_LIMIT = 120.0

_logger = logging.getLogger(__name__)


async def _run_cycle(config: Config) -> bool:
    """Find the light and repair it once. Log a failure and return whether the cycle succeeded."""
    try:
        async with asyncio.timeout(CYCLE_LIMIT):
            device = await discovery.find_device(address=config.address)
            if device is None:
                _logger.warning("event=light_not_found")
                return False
            await client.repair(device, config.time_zone, restore_pro=config.restore_pro)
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


async def _run_cycles(config: Config, stopping: asyncio.Event) -> None:
    retry_delay = config.retry_delay
    while True:
        succeeded = await _run_cycle(config)
        # An error during the cleanup can replace the cancellation, and then looks like a failure.
        if stopping.is_set():
            return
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
    """
    task = asyncio.current_task()
    assert task is not None
    stopping = asyncio.Event()

    def stop() -> None:
        # A second cancellation could interrupt the disconnection.
        if not stopping.is_set():
            stopping.set()
            task.cancel()

    loop = asyncio.get_running_loop()
    signals = (signal.SIGTERM, signal.SIGINT)
    for number in signals:
        loop.add_signal_handler(number, stop)
    try:
        _logger.info(
            "event=started time_zone=%s interval_seconds=%d restore_pro=%s",
            config.time_zone,
            config.interval,
            str(config.restore_pro).lower(),
        )
        if once:
            succeeded = await _run_cycle(config)
        else:
            await _run_cycles(config, stopping)
            succeeded = True
    except asyncio.CancelledError:
        if not stopping.is_set():
            raise
        succeeded = not once
    finally:
        for number in signals:
            loop.remove_signal_handler(number)
    if stopping.is_set():
        _logger.info("event=stopped")
    return succeeded
