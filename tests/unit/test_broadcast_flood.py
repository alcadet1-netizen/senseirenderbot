"""A broadcast must wait out Telegram's RetryAfter, not drop throttled users."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import SendMessage

from src.services.broadcast_service import BroadcastMessage, BroadcastService


def make_service(ids):
    """Cursor mock mirroring motor: find(query, projection) is async-iterable."""
    calls = []

    class FakeCursor:
        def __init__(self, ids, query, projection):
            self.ids, self.query, self.projection = ids, query, projection

        def __aiter__(self):
            async def gen():
                for i in self.ids:
                    yield {"id": i}
            return gen()

    def find(query, projection=None):
        calls.append((query, projection))
        return FakeCursor(ids, query, projection)

    users = SimpleNamespace(find=find,
                            count_documents=AsyncMock(return_value=len(ids)))
    service = BroadcastService(SimpleNamespace(database=SimpleNamespace(users=users)))
    return service, calls


@pytest.mark.asyncio
async def test_recipients_stream_with_projection(no_sleep):
    service, calls = make_service([1, 2, 3])

    async def send_func(uid, message):
        return True

    result = await service.broadcast(msg(), send_func, delay=0.0)
    assert (result.success, result.total) == (3, 3)
    assert calls == [({"is_banned": {"$ne": True}}, {"id": 1, "_id": 0})]


@pytest.mark.asyncio
async def test_get_users_projects_only_ids():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock as AM
    seen = {}

    class Cursor:
        def __init__(self, ids, q, p):
            seen['q'], seen['p'] = q, p

        def __aiter__(self):
            async def gen():
                for i in range(2):
                    yield {"id": i, "username": "x"}
            return gen()

    users = SimpleNamespace(find=lambda q, p=None: Cursor([0, 1], q, p))
    service = BroadcastService(SimpleNamespace(database=SimpleNamespace(users=users)))
    assert await service.get_users() == [0, 1]
    assert seen == {'q': {"is_banned": {"$ne": True}}, 'p': {"id": 1, "_id": 0}}


@pytest.fixture
def no_sleep(monkeypatch):
    calls = []
    async def record(seconds):
        calls.append(seconds)
    monkeypatch.setattr('src.services.broadcast_service.asyncio.sleep', record)
    return calls


def retry_after(seconds):
    return TelegramRetryAfter(method=SendMessage(chat_id=1, text='x'),
                              message='Bad Request: too many requests',
                              retry_after=seconds)


@pytest.mark.asyncio
async def test_flood_wait_is_waited_out_and_the_recipient_is_kept(no_sleep):
    service, _ = make_service([1, 2])
    attempts = []

    async def send_func(uid, message):
        attempts.append(uid)
        if len(attempts) == 1:
            raise retry_after(3)
        return True

    result = await service.broadcast(msg(), send_func, delay=0.05)
    assert (result.success, result.failed, result.blocked) == (2, 0, 0)
    assert attempts == [1, 1, 2]  # throttled user retried, not dropped
    assert any(s >= 3 for s in no_sleep)


@pytest.mark.asyncio
async def test_persistent_flood_wait_fails_loudly_after_bounded_retries(no_sleep):
    service, _ = make_service([1])
    attempts = []

    async def send_func(uid, message):
        attempts.append(uid)
        raise retry_after(1)

    result = await service.broadcast(msg(), send_func, delay=0.05, flood_retries=2)
    assert (result.success, result.failed) == (0, 1)
    assert len(attempts) == 3  # initial attempt + 2 retries, then give up
    assert len([s for s in no_sleep if s >= 1]) == 2


@pytest.mark.asyncio
async def test_blocked_users_are_still_classified(no_sleep):
    service, _ = make_service([1])

    async def send_func(uid, message):
        raise TelegramBadRequest(method=SendMessage(chat_id=1, text='x'),
                                 message='Bad Request: Forbidden: bot was blocked by the user')

    result = await service.broadcast(msg(), send_func, delay=0.05)
    assert (result.success, result.failed, result.blocked) == (0, 0, 1)


@pytest.mark.asyncio
async def test_handler_send_msg_propagates_retry_after_and_swallows_rest():
    from src.bot.handlers.broadcast import send_msg

    class FakeBot:
        def __init__(self, exc):
            self.exc = exc

        async def send_message(self, uid, text, parse_mode=None):
            if self.exc is not None:
                raise self.exc
            return True

    m = msg()
    with pytest.raises(TelegramRetryAfter):
        await send_msg(FakeBot(retry_after(2)), 1, m)
    blocked = FakeBot(TelegramBadRequest(method=SendMessage(chat_id=1, text='x'),
                                         message='Forbidden: bot was blocked by the user'))
    assert await send_msg(blocked, 1, m) is False
    assert await send_msg(FakeBot(None), 1, m) is True


def msg():
    return BroadcastMessage(text='hi')
