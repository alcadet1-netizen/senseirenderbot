"""Telegram file_id cache for reusable media.

Sending the same picture to Telegram uploads the bytes through this
process (Render egress) every single time. Once Telegram has accepted a
file it hands back a file_id that any chat can reuse, so later sends
cost a ~1 KB API call instead of the full upload. Ids are stored in
Mongo (`media_file_ids`), keyed by a stable media key.

Every operation is fail-open: a missing container/database, a storage
error, or a rejected id must never break delivery — callers simply fall
back to uploading the file as before.
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def _collection(container):
    try:
        mongo_client = getattr(container, 'mongo_client', None)
        if mongo_client is None:
            return None
        database = getattr(mongo_client, 'database', None)
        if database is None:
            return None
        return database.media_file_ids
    except Exception:
        logger.warning('media file_id storage unavailable', exc_info=True)
        return None


async def get_file_id(container, key: str, kind: str) -> Optional[str]:
    """Cached file_id for `key`/`kind`, or None on miss/unavailable."""
    coll = _collection(container)
    if coll is None or not key:
        return None
    try:
        doc = await coll.find_one({'_id': key})
    except Exception:
        logger.warning('media file_id lookup failed key=%s', key, exc_info=True)
        return None
    if not doc or doc.get('kind') != kind:
        return None
    file_id = doc.get('file_id')
    return file_id if isinstance(file_id, str) and file_id else None


async def store_file_id(container, key: str, kind: str, file_id) -> None:
    """Remember a freshly uploaded file's id under `key` (best effort)."""
    coll = _collection(container)
    if coll is None or not key or not isinstance(file_id, str) or not file_id:
        return
    try:
        await coll.update_one(
            {'_id': key},
            {'$set': {'kind': kind, 'file_id': file_id}},
            upsert=True)
    except Exception:
        logger.warning('media file_id store failed key=%s', key, exc_info=True)


async def delete_file_id(container, key: str) -> None:
    """Forget a cached id (Telegram rejected it); next send re-uploads."""
    coll = _collection(container)
    if coll is None or not key:
        return
    try:
        await coll.delete_one({'_id': key})
    except Exception:
        logger.warning('media file_id delete failed key=%s', key, exc_info=True)


def extract_photo_file_id(message) -> Optional[str]:
    """Largest photo size's file_id from a sent message, if present."""
    try:
        photos = getattr(message, 'photo', None)
        if photos:
            file_id = photos[-1].file_id
            if isinstance(file_id, str) and file_id:
                return file_id
    except Exception:
        pass
    return None


def extract_animation_file_id(message) -> Optional[str]:
    """Animation file_id from a sent message, if present."""
    try:
        animation = getattr(message, 'animation', None)
        file_id = animation.file_id if animation is not None else None
        if isinstance(file_id, str) and file_id:
            return file_id
    except Exception:
        pass
    return None
