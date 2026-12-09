"""Financial hot-path indexes must be created idempotently and never crash startup."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pymongo.errors import OperationFailure

from src.infra.mongo.financial_collections import (
    FINANCIAL_INDEXES, ensure_financial_indexes, ensure_leaderboard_indexes)


class FakeDB(dict):
    def __getitem__(self, name):
        return self.setdefault(name, SimpleNamespace(create_index=AsyncMock()))


@pytest.mark.asyncio
async def test_creates_every_configured_index():
    db = FakeDB()
    assert await ensure_financial_indexes(db) == []
    for name, keys, options in FINANCIAL_INDEXES:
        db[name].create_index.assert_awaited_once_with(keys, **options)


@pytest.mark.asyncio
async def test_duplicate_data_fails_visible_but_not_fatal():
    db = FakeDB()
    db['users'].create_index = AsyncMock(
        side_effect=OperationFailure('dup keys', code=11000))
    failed = await ensure_financial_indexes(db)
    assert failed == ["users:[('id', 1)]"]
    # The other indexes are still attempted.
    assert db['tickets'].create_index.await_count == 1


@pytest.mark.asyncio
async def test_unexpected_errors_are_reported_per_collection():
    db = FakeDB()
    db['tickets'].create_index = AsyncMock(side_effect=OSError('offline'))
    assert await ensure_financial_indexes(db) == ["tickets:[('code', 1)]"]


def test_leaderboard_specs_cover_every_senseitop_sort():
    from src.infra.mongo.financial_collections import LEADERBOARD_INDEXES
    covered = {tuple(keys) for name, keys, _ in LEADERBOARD_INDEXES if name == 'users'}
    assert covered == {(('xp', -1),), (('coins', -1),), (('messages_count', -1),)}


@pytest.mark.asyncio
async def test_leaderboard_indexes_created_idempotently():
    from src.infra.mongo.financial_collections import LEADERBOARD_INDEXES
    db = FakeDB()
    assert await ensure_leaderboard_indexes(db) == []
    for name, keys, options in LEADERBOARD_INDEXES:
        db[name].create_index.assert_any_call(keys, **options)


@pytest.mark.asyncio
async def test_leaderboard_failure_is_reported_but_not_fatal():
    from src.infra.mongo.financial_collections import LEADERBOARD_INDEXES
    db = FakeDB()
    db['users'].create_index = AsyncMock(side_effect=OSError('offline'))
    failed = await ensure_leaderboard_indexes(db)
    # One shared users mock: every users spec fails and is reported by name.
    assert failed == [f"users:{keys}" for name, keys, _ in LEADERBOARD_INDEXES
                      if name == 'users']
    # The other collections are still attempted.
    assert db['tickets'].create_index.await_count == 1
