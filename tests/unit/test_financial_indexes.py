"""Financial hot-path indexes must be created idempotently and never crash startup."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pymongo.errors import OperationFailure

from src.infra.mongo.financial_collections import FINANCIAL_INDEXES, ensure_financial_indexes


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
