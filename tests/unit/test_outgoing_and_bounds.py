"""Free-tier RAM/latency wins: bounded queues, shared flood backoff, image cache."""
import asyncio
from collections import OrderedDict
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from src.bot.middlewares.user_activity import Notification, NotificationQueue, NotificationType
from src.core.telegram_outgoing import send_with_backoff


def retry_after(seconds):
    return TelegramRetryAfter(method=SendMessage(chat_id=1, text='x'),
                              message='too many requests', retry_after=seconds)


@pytest.mark.asyncio
async def test_send_with_backoff_waits_and_retries(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr('src.core.telegram_outgoing.asyncio.sleep', fake_sleep)
    attempts = []

    async def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise retry_after(2)
        return 'sent'

    assert await send_with_backoff(flaky) == 'sent'
    assert len(attempts) == 2 and waits == [2.1]


@pytest.mark.asyncio
async def test_send_with_backoff_reraises_after_bounded_retries(monkeypatch):
    async def no_sleep(seconds):
        pass

    monkeypatch.setattr('src.core.telegram_outgoing.asyncio.sleep', no_sleep)
    calls = {'n': 0}

    async def always_throttled():
        calls['n'] += 1
        raise retry_after(1)

    with pytest.raises(TelegramRetryAfter):
        await send_with_backoff(always_throttled, retries=2)
    assert calls['n'] == 3


@pytest.mark.asyncio
async def test_send_with_backoff_passes_arguments_through():
    seen = {}

    async def sender(chat_id, text, parse_mode=None):
        seen.update(chat_id=chat_id, text=text, parse_mode=parse_mode)
        return True

    assert await send_with_backoff(sender, 42, 'hi', parse_mode='HTML') is True
    assert seen == {'chat_id': 42, 'text': 'hi', 'parse_mode': 'HTML'}


def test_notification_queue_is_bounded_and_sacrifices_low_priority():
    queue = NotificationQueue()
    queue.MAX_QUEUE_SIZE = 5
    for i in range(5):
        queue.add(Notification(type=NotificationType.LEVEL_UP, user=NS(id=i),
                               chat_id=i, text=f'hi{i}', priority=1, silent=True))
    assert len(queue._queue) == 5
    # low-priority overflow is dropped outright
    queue.add(Notification(type=NotificationType.RANDOM_PHRASE, user=NS(id=9),
                           chat_id=9, text='meme', priority=-1, silent=True))
    assert len(queue._queue) == 5
    # a normal notification evicts low-priority entries first, then the oldest
    queue._queue.append(Notification(type=NotificationType.RANDOM_PHRASE,
                                     user=NS(id=8), chat_id=8, text='x',
                                     priority=-1, silent=True))
    queue.add(Notification(type=NotificationType.ACHIEVEMENT, user=NS(id=10),
                           chat_id=10, text='new', priority=1, silent=True))
    assert len(queue._queue) <= 6
    assert all(n.priority >= 0 for n in queue._queue)


def _gridfs_service():
    from src.services.hedgehog_gridfs import HedgehogGridFS
    service = HedgehogGridFS.__new__(HedgehogGridFS)
    service._cache = OrderedDict()
    return service


@pytest.mark.asyncio
async def test_gridfs_cache_hits_avoid_repeat_downloads():
    from bson import ObjectId
    service = _gridfs_service()
    downloads = {'n': 0}

    class Bucket:
        async def open_download_stream(self, file_id):
            downloads['n'] += 1
            return NS(read=AsyncMock(return_value=b'jpeg-bytes'))

    service._bucket = Bucket()
    oid = ObjectId()
    first = await service.get_image_by_id(oid)
    second = await service.get_image_by_id(oid)
    assert first == second == b'jpeg-bytes'
    assert downloads['n'] == 1  # the second read never reached GridFS


@pytest.mark.asyncio
async def test_gridfs_cache_evicts_oldest_and_reupload_invalidates():
    from src.services.hedgehog_gridfs import HedgehogGridFS
    service = _gridfs_service()
    service.CACHE_MAX_IMAGES = 2
    for i in range(3):
        service._cache_put(f'img-{i}', bytes([i]))
    assert list(service._cache) == ['img-1', 'img-2']  # img-0 evicted
    # a re-upload invalidates the cached bytes for that filename
    service._cache_put('hero.jpg', b'old')
    service._bucket = NS(open_upload_stream=lambda *a, **k: NS(
        write=AsyncMock(), close=AsyncMock(), _id='x'))
    await service.upload_image('hero.jpg', b'new-bytes')
    assert 'hero.jpg' not in service._cache
