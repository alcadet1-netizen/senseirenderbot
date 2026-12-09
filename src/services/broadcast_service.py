"""
📢 Сервис рассылки.
"""

import asyncio
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Callable, List, Optional
from datetime import datetime, timezone

from aiogram.exceptions import TelegramRetryAfter

from src.core.config import settings
from src.infra.mongo.client import MongoClient

logger = logging.getLogger(__name__)


class MediaType(Enum):
    NONE = "none"
    PHOTO = "photo"
    GIF = "gif"
    VIDEO = "video"
    DOCUMENT = "document"


@dataclass
class BroadcastMessage:
    text: Optional[str] = None
    media_type: MediaType = MediaType.NONE
    media_id: Optional[str] = None

    def is_valid(self) -> bool:
        return bool(self.text) or (self.media_type != MediaType.NONE and self.media_id)


@dataclass
class BroadcastResult:
    total: int = 0
    success: int = 0
    failed: int = 0
    blocked: int = 0

    @property
    def success_rate(self) -> float:
        return (self.success / self.total * 100) if self.total > 0 else 0


class BroadcastService:
    """Сервис для рассылки сообщений."""

    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client
        self.db = mongo_client.database
        self.users = self.db.users
        self._pending: Optional[BroadcastMessage] = None

    async def get_users(self) -> List[int]:
        """Получить список id пользователей для рассылки (только нужные поля)."""
        cursor = self.users.find({"is_banned": {"$ne": True}}, {"id": 1, "_id": 0})
        return [doc["id"] async for doc in cursor]

    async def get_count(self) -> int:
        """Получить количество пользователей для рассылки."""
        # Count on MongoDB rather than loading every full profile into memory.
        # Keep exactly the same eligibility predicate as the broadcast itself.
        return await self.users.count_documents({"is_banned": {"$ne": True}})

    def set_pending(self, msg: BroadcastMessage):
        self._pending = msg

    def get_pending(self) -> Optional[BroadcastMessage]:
        return self._pending

    def clear_pending(self):
        self._pending = None

    @staticmethod
    async def _send_with_flood_backoff(
            send_func: Callable, uid: int, message: BroadcastMessage,
            max_retries: int = 3) -> bool:
        """Honor Telegram's RetryAfter instead of dropping the recipient.

        aiogram raises ``TelegramRetryAfter`` when the global send limit is
        hit. Waiting the requested time and retrying is the only correct
        reaction: counting the recipient as failed and continuing would
        silently drop most of a large broadcast exactly when Telegram is
        throttling the hardest.
        """
        for attempt in range(max_retries + 1):
            try:
                return await send_func(uid, message)
            except TelegramRetryAfter as exc:
                if attempt >= max_retries:
                    raise
                await asyncio.sleep(float(exc.retry_after) + 0.1)
        return False

    async def broadcast(
        self,
        message: BroadcastMessage,
        send_func: Callable,
        delay: float = 0.05,
        on_progress: Optional[Callable] = None,
        flood_retries: int = 3
    ) -> BroadcastResult:
        """Рассылка сообщений.

        Streams recipient ids from Mongo instead of materialising every
        profile: at a multi-million audience the old ``to_list(length=None)``
        would hold the whole collection in memory for the entire run. The
        eligibility predicate is exactly the one ``get_count`` counts with.
        """
        result = BroadcastResult(total=await self.get_count())
        step = max(1, result.total // 10)
        cursor = self.users.find({"is_banned": {"$ne": True}}, {"id": 1, "_id": 0})
        processed = 0
        async for doc in cursor:
            uid = doc["id"]
            processed += 1
            try:
                if await self._send_with_flood_backoff(send_func, uid, message, flood_retries):
                    result.success += 1
                else:
                    result.failed += 1
            except Exception as e:
                err = str(e).lower()
                if "blocked" in err or "deactivated" in err:
                    result.blocked += 1
                else:
                    result.failed += 1

            if on_progress and processed % step == 0:
                await on_progress(processed, result.total)
            await asyncio.sleep(delay)

        return result