"""Free-tier hardening: modest Mongo pool and a TTL cache for leaderboard reads.

Render free tier runs one 512MB process; free shared Mongo tiers cap and
bill per open connection and every leaderboard query sorts the whole users
collection. These tests pin both behaviors.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.user_service import UserService


# ---------------------------------------------------------------- Mongo pool

def install_client_env(monkeypatch, uri, pool_size=25):
    from src.infra.mongo import client as client_module
    created = {}

    class FakeClient:
        def __init__(self, uri, **kwargs):
            created['uri'] = uri
            created['kwargs'] = kwargs

        def __getitem__(self, name):
            created['db'] = name
            return SimpleNamespace(command=AsyncMock(return_value=True))

    monkeypatch.setattr(client_module, 'AsyncIOMotorClient', FakeClient)
    monkeypatch.setattr(client_module, 'settings',
                        SimpleNamespace(mongo_uri=uri, mongo_db='',
                                        mongo_max_pool_size=pool_size))
    return created


@pytest.mark.asyncio
async def test_pool_size_defaults_are_explicit_for_shared_mongo(monkeypatch):
    from src.infra.mongo.client import MongoClient
    created = install_client_env(
        monkeypatch, 'mongodb://user:pass@host:27017/sensei?tls=true', pool_size=25)
    service = MongoClient()
    await service.connect()
    assert created['kwargs'] == {'maxPoolSize': 25}
    assert created['db'] == 'sensei'


@pytest.mark.asyncio
async def test_uri_max_pool_size_wins_over_the_default(monkeypatch):
    from src.infra.mongo.client import MongoClient
    created = install_client_env(
        monkeypatch, 'mongodb://host:27017/sensei?maxPoolSize=7&tls=true')
    await MongoClient().connect()
    assert created['kwargs'] == {}


# ------------------------------------------------------- leaderboard TTL cache

class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *args):
        return self

    def limit(self, value):
        return self

    def __aiter__(self):
        async def gen():
            for doc in self._docs:
                yield doc
        return gen()


class FakeUsers:
    def __init__(self, docs):
        self.docs = docs
        self.find_calls = 0

    def find(self, *args, **kwargs):
        self.find_calls += 1
        return FakeCursor(self.docs)


def make_service(users):
    from src.services.level_service import LevelService
    service = UserService.__new__(UserService)
    service.users = users
    service.level_service = LevelService()
    return service


@pytest.mark.asyncio
async def test_repeated_top_reads_serve_from_the_ttl_cache():
    users = FakeUsers([{'id': 1, 'username': 'a', 'xp': 320},
                       {'id': 2, 'username': 'b', 'xp': 10}])
    service = make_service(users)
    first = await service.get_top_by_xp(10)
    second = await service.get_top_by_xp(10)
    assert first == second and first[0]['level'] == 1
    assert users.find_calls == 1  # the second read never reached Mongo


@pytest.mark.asyncio
async def test_distinct_limits_are_cached_under_distinct_keys():
    users = FakeUsers([{'id': 1, 'username': 'a', 'xp': 5}])
    service = make_service(users)
    await service.get_top_by_xp(5)
    await service.get_top_by_xp(10)
    assert users.find_calls == 2


@pytest.mark.asyncio
async def test_mongo_failure_is_never_cached():
    users = FakeUsers([])
    service = make_service(users)

    def broken_find(*args, **kwargs):
        users.find_calls += 1
        raise RuntimeError('offline')

    users.find = broken_find
    assert await service.get_top_by_xp(10) == []
    assert await service.get_top_by_xp(10) == []
    assert users.find_calls == 2  # retried after the hiccup, not blanked


@pytest.mark.asyncio
async def test_cache_expires_after_the_ttl(monkeypatch):
    from src.services import user_service as user_service_module
    users = FakeUsers([{'id': 1, 'username': 'a', 'xp': 5}])
    service = make_service(users)
    await service.get_top_by_xp(10)
    real_monotonic = user_service_module.time.monotonic
    monkeypatch.setattr(user_service_module.time, 'monotonic',
                        lambda: real_monotonic() + 60)
    await service.get_top_by_xp(10)
    assert users.find_calls == 2


@pytest.mark.asyncio
async def test_katana_top_error_shape_is_preserved_and_not_cached():
    service = UserService.__new__(UserService)

    class Boom:
        def find(self, *a, **k):
            raise RuntimeError('offline')

        async def count_documents(self, *a, **k):
            raise RuntimeError('offline')

    service.users = Boom()
    first = await service.get_top_by_katana()
    second = await service.get_top_by_katana()
    assert first == second == {'items': [], 'total': 0}
