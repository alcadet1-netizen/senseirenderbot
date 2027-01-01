"""Telegram file_id cache: hit/miss semantics and fail-open behaviour.

The cache must never break delivery: missing Mongo, missing container or
a rejecting storage all degrade to "upload as before".
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendAnimation

from src.bot.presenters.daily_hedgehog import picture
from src.bot.presenters.katana_presenter import send_current_katana
from src.services.media_file_cache import (
    delete_file_id,
    extract_animation_file_id,
    extract_photo_file_id,
    get_file_id,
    store_file_id,
)
from src.widgets.katana_models import model_index


class FakeCollection:
    def __init__(self):
        self.docs = {}

    async def find_one(self, query):
        doc = self.docs.get(query['_id'])
        return dict(doc) if doc else None

    async def update_one(self, query, update, upsert=False):
        doc = dict(self.docs.get(query['_id'], {'_id': query['_id']}))
        doc.update(update['$set'])
        self.docs[query['_id']] = doc
        return SimpleNamespace(upserted_id=query['_id'])

    async def delete_one(self, query):
        self.docs.pop(query['_id'], None)
        return SimpleNamespace(deleted_count=1)


class BrokenCollection:
    async def find_one(self, query):
        raise RuntimeError('mongo down')

    async def update_one(self, *args, **kwargs):
        raise RuntimeError('mongo down')

    async def delete_one(self, query):
        raise RuntimeError('mongo down')


def make_container(collection):
    database = SimpleNamespace(media_file_ids=collection)
    return SimpleNamespace(mongo_client=SimpleNamespace(database=database))


@pytest.mark.asyncio
async def test_store_then_get_roundtrip_and_kind_match():
    coll = FakeCollection()
    container = make_container(coll)
    assert await get_file_id(container, 'k1', 'photo') is None
    await store_file_id(container, 'k1', 'photo', 'ABC')
    assert await get_file_id(container, 'k1', 'photo') == 'ABC'
    assert await get_file_id(container, 'k1', 'animation') is None
    await delete_file_id(container, 'k1')
    assert await get_file_id(container, 'k1', 'photo') is None


@pytest.mark.asyncio
async def test_store_ignores_non_string_ids():
    coll = FakeCollection()
    container = make_container(coll)
    await store_file_id(container, 'k1', 'photo', MagicMock())
    await store_file_id(container, 'k1', 'photo', '')
    await store_file_id(container, 'k1', 'photo', None)
    assert coll.docs == {}


@pytest.mark.asyncio
async def test_cache_is_fail_open_without_container_or_storage():
    assert await get_file_id(None, 'k', 'photo') is None
    await store_file_id(None, 'k', 'photo', 'ABC')  # no raise
    await delete_file_id(None, 'k')
    bare = SimpleNamespace()  # no mongo_client at all
    assert await get_file_id(bare, 'k', 'photo') is None
    await store_file_id(bare, 'k', 'photo', 'ABC')
    broken = make_container(BrokenCollection())
    assert await get_file_id(broken, 'k', 'photo') is None
    await store_file_id(broken, 'k', 'photo', 'ABC')  # no raise
    await delete_file_id(broken, 'k')


def test_extractors_take_largest_photo_and_animation():
    message = SimpleNamespace(
        photo=[SimpleNamespace(file_id='small'), SimpleNamespace(file_id='big')],
        animation=SimpleNamespace(file_id='ANIM'))
    assert extract_photo_file_id(message) == 'big'
    assert extract_animation_file_id(message) == 'ANIM'
    assert extract_photo_file_id(SimpleNamespace(photo=None)) is None
    assert extract_animation_file_id(SimpleNamespace(animation=None)) is None
    weird = SimpleNamespace(photo=[SimpleNamespace(file_id=123)])
    assert extract_photo_file_id(weird) is None


@pytest.mark.asyncio
async def test_katana_showcase_uses_cached_animation_id():
    index = model_index(245.5)
    coll = FakeCollection()
    coll.docs[f'katana:showcase:anim:{index}'] = {
        '_id': f'katana:showcase:anim:{index}', 'kind': 'animation',
        'file_id': 'CACHED-ANIM'}
    message = SimpleNamespace(
        answer_animation=AsyncMock(), answer_photo=AsyncMock(), answer=AsyncMock())
    await send_current_katana(message, 245.5, container=make_container(coll))
    message.answer_animation.assert_awaited_once()
    assert message.answer_animation.await_args.args[0] == 'CACHED-ANIM'
    message.answer_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_katana_showcase_uploads_then_caches_file_id():
    index = model_index(245.5)
    coll = FakeCollection()
    sent = SimpleNamespace(
        animation=SimpleNamespace(file_id='FRESH-ANIM'), photo=None)
    message = SimpleNamespace(
        answer_animation=AsyncMock(return_value=sent),
        answer_photo=AsyncMock(), answer=AsyncMock())
    await send_current_katana(message, 245.5, container=make_container(coll))
    # First send still uploads a file object...
    assert not isinstance(message.answer_animation.await_args.args[0], str)
    # ...and its returned file_id is remembered for next time.
    key = f'katana:showcase:anim:{index}'
    assert coll.docs[key]['file_id'] == 'FRESH-ANIM'


@pytest.mark.asyncio
async def test_katana_showcase_rejected_cache_reuploads_and_replaces():
    index = model_index(245.5)
    coll = FakeCollection()
    key = f'katana:showcase:anim:{index}'
    coll.docs[key] = {'_id': key, 'kind': 'animation', 'file_id': 'STALE'}
    sent = SimpleNamespace(
        animation=SimpleNamespace(file_id='FRESH2'), photo=None)
    rejected = TelegramBadRequest(
        method=SendAnimation(chat_id=1, animation='STALE'),
        message='Bad Request: wrong file identifier/HTTP url specified')
    message = SimpleNamespace(
        answer_animation=AsyncMock(side_effect=[rejected, sent]),
        answer_photo=AsyncMock(), answer=AsyncMock())
    await send_current_katana(message, 245.5, container=make_container(coll))
    assert message.answer_animation.await_count == 2
    assert coll.docs[key]['file_id'] == 'FRESH2'


@pytest.mark.asyncio
async def test_hedgehog_picture_cache_hit_skips_gridfs():
    class ExplodingGridFS:
        async def get_image(self, name):
            raise AssertionError('must not download on cache hit')

    coll = FakeCollection()
    coll.docs['hedgehog:name:hog.jpg'] = {
        '_id': 'hedgehog:name:hog.jpg', 'kind': 'photo', 'file_id': 'HOG-ID'}
    container = make_container(coll)
    container.hedgehog_gridfs = ExplodingGridFS()
    payload, key = await picture(container, '7', 'hog.jpg')
    assert payload == 'HOG-ID'
    assert key == 'hedgehog:name:hog.jpg'
