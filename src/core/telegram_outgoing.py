"""One shared way to talk to Telegram from background code.

When Telegram throttles us, it tells us exactly how long to wait
(``TelegramRetryAfter``). Background senders that swallow that error lose the
recipient; senders that crash lose the loop. Every loop-driven sender should
route its calls through :func:`send_with_backoff` — wait the requested time
and retry, bounded.
"""
import asyncio
import logging

from aiogram.exceptions import TelegramRetryAfter

logger = logging.getLogger(__name__)

DEFAULT_RETRIES = 3


async def send_with_backoff(func, *args, retries: int = DEFAULT_RETRIES, **kwargs):
    """Call ``func(*args, **kwargs)`` honouring Telegram's RetryAfter window.

    Waits ``retry_after`` (+0.1s buffer) and retries the same call up to
    ``retries`` times; the final failure is re-raised for the caller's own
    error policy. One-off command replies can skip this helper — it exists
    for loops where a dropped recipient means a lost message forever.
    """
    for attempt in range(retries + 1):
        try:
            return await func(*args, **kwargs)
        except TelegramRetryAfter as exc:
            if attempt >= retries:
                raise
            wait = float(exc.retry_after) + 0.1
            logger.warning('Telegram flood control: retrying in %.1fs (attempt %s/%s)',
                           wait, attempt + 1, retries)
            await asyncio.sleep(wait)
    raise RuntimeError('unreachable')  # pragma: no cover
