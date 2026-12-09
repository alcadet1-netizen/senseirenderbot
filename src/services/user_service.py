"""
👤 Сервис пользователей.
"""

from pymongo.errors import DuplicateKeyError
from typing import Any, List, Optional
from motor.motor_asyncio import AsyncIOMotorDatabase
from src.domain.tickets import active_ticket_filter
from src.core.exceptions import UserNotFoundError
from src.infra.mongo.client import MongoClient
from src.services.level_service import LevelService
from src.services.emission_service import EmissionService
from src.core.constants import STARTER_XP, STARTER_COINS, STARTER_KATANA_LENGTH
import logging
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class UserService:
    """Сервис для работы с пользователями."""

    @staticmethod
    def new_profile(
        user_id: int,
        *,
        username: Optional[str] = None,
        first_name: str = "",
        last_name: Optional[str] = None,
        is_bot: bool = False,
        coins: float = 0.0,
        created_at=None,
    ) -> dict:
        """The one canonical shape of a freshly registered player.

        Every registration path builds the document here so a new account
        cannot end up without a katana, with a different level, or with a
        different starter length depending on which handler created it.
        ``coins`` is the starter amount the emission service actually allowed.
        """
        stamp = created_at or datetime.now(timezone.utc)
        return {
            "id": user_id,
            "username": username,
            "first_name": first_name,
            "last_name": last_name,
            "is_bot": is_bot,
            "xp": STARTER_XP,
            "coins": coins,
            "messages_count": 0,
            "wins": 0,
            "losses": 0,
            "daily_streak": 0,
            "last_daily": None,
            "is_banned": False,
            "ban_reason": None,
            "is_muted": False,
            "mute_until": None,
            "has_katana": True,
            "katana_length": STARTER_KATANA_LENGTH,
            "last_katana_up": None,
            "referrer_id": None,
            "referral_count": 0,
            "can_receive_broadcast": True,
            "created_at": stamp,
            "updated_at": stamp,
        }

    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client
        self.db: AsyncIOMotorDatabase = mongo_client.database
        self.level_service = LevelService()
        self.emission = EmissionService(mongo_client)
        # Collections
        self.users = self.db.users
        self.tickets = self.db.tickets
        self.transactions = self.db.transactions
        self.achievements = self.db.user_achievements
        self.daily_claims = self.db.daily_claims

    # Leaderboard TTL cache: on a free shared Mongo tier every /senseitop
    # query is a sort over the whole users collection on a contended
    # cluster. Top rows are advisory, so 30 seconds of staleness costs
    # nothing and command spam stops hammering the database. Failures are
    # never cached — a Mongo hiccup must not blank the board for the TTL.
    TOP_CACHE_TTL_SECONDS = 30.0
    TOP_CACHE_MAX_ENTRIES = 64

    async def _cached_top(self, kind: str, limit: int, loader, on_error: Any,
                          offset: int = 0) -> Any:
        """Serve one leaderboard read through the short TTL cache."""
        cache = getattr(self, '_top_cache', None)
        if cache is None:
            cache = {}
            self._top_cache = cache
        now = time.monotonic()
        key = (kind, int(limit), int(offset))
        hit = cache.get(key)
        if hit is not None and now < hit[0]:
            return hit[1]
        try:
            value = await loader()
        except Exception as e:
            logger.error(f"Error in top '{kind}': {e}")
            return on_error
        if len(cache) >= self.TOP_CACHE_MAX_ENTRIES:
            cache.clear()
        cache[key] = (now + self.TOP_CACHE_TTL_SECONDS, value)
        return value

    async def set_language(self, user_id: int, lang: str) -> None:
        """Persist the user's notification language ('ru'/'en')."""
        await self.users.update_one({'id': user_id}, {'$set': {'language': lang}})

    async def mark_hint(self, user_id: int, key: str) -> bool:
        """Atomically claim one onboarding hint; True means "we show it"."""
        result = await self.users.update_one(
            {'id': user_id, f'hints.{key}': {'$ne': True}},
            {'$set': {f'hints.{key}': True}})
        return result.matched_count == 1

    async def get_profile(self, user_id: int) -> Optional[dict]:
        """Получить профиль пользователя."""
        try:
            user = await self.users.find_one({"id": user_id})
            if not user:
                return None

            # Count tickets (only non-burned)
            tickets_count = await self.tickets.count_documents(active_ticket_filter(user_id=user_id))
            # Count achievements
            achievements_count = await self.achievements.count_documents({"user_id": user_id})

            # Check for special roles based on achievements
            role = None
            if await self.achievements.find_one({"user_id": user_id, "achievement_id": "duel_master"}):
                role = "Ронин"

            level = self.level_service.get_level(user.get("xp", 0))
            level_name = self.level_service.get_level_name(level)
            xp_next = self.level_service.get_xp_for_next_level(level)

            return {
                "id": user.get("id"),
                "username": user.get("username"),
                "first_name": user.get("first_name", ""),
                "last_name": user.get("last_name"),
                "xp": user.get("xp", 0),
                "level": level,
                "level_name": level_name,
                "xp_next": xp_next,
                "coins": user.get("coins", 0.0),
                "tickets": tickets_count,
                "messages": user.get("messages_count", 0),
                "streak": user.get("daily_streak", 0),
                "has_katana": user.get("has_katana", False),
                "katana_length": user.get("katana_length", 0.0),
                "achievements_count": achievements_count,
                "wins": user.get("wins", 0),
                "losses": user.get("losses", 0),
                "is_banned": user.get("is_banned", False),
                "created_at": user.get("created_at"),
                "referrer_id": user.get("referrer_id"),
                "referral_count": user.get("referral_count", 0),
                "role": role,
            }
        except Exception as e:
            logger.error(f"Error in get_profile for user {user_id}: {e}")
            return None

    async def get_or_create(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: str = "",
        last_name: Optional[str] = None,
        is_bot: bool = False,
    ) -> dict:
        """Получить или создать пользователя."""
        try:
            user = await self.users.find_one({"id": user_id})
            if user:
                # Update if needed
                update_data = {}
                if username is not None:
                    update_data["username"] = username
                if first_name:
                    update_data["first_name"] = first_name
                if last_name is not None:
                    update_data["last_name"] = last_name
                if update_data:
                    await self.users.update_one({"id": user_id}, {"$set": update_data})
                    user.update(update_data)
                return {"user": user, "created": False}
            else:
                # Starter coins are new emission: reserve them under the
                # global cap before creating the profile. If the cap is already
                # exhausted the player is registered with zero balance.
                try:
                    starter = await self.emission.reserve_starter(user_id, STARTER_COINS)
                except Exception:
                    logger.exception("Starter emission unavailable for user=%s", user_id)
                    starter = 0.0
                new_user = self.new_profile(
                    user_id, username=username, first_name=first_name,
                    last_name=last_name, is_bot=is_bot, coins=starter,
                )
                try:
                    await self.users.insert_one(new_user)
                except DuplicateKeyError:
                    # A duplicate-key rejection guarantees this insert was not applied.
                    if starter:
                        await self.emission.release(starter, f"starter:{user_id}")
                    raise
                except Exception:
                    # A timeout can follow a successful insert. Keep the reservation
                    # rather than reopening issuance that may already be credited.
                    logger.warning("Starter reservation retained after uncertain insert: user=%s", user_id)
                    raise
                return {"user": new_user, "created": True}
        except Exception as e:
            logger.error(f"Error in get_or_create for user {user_id}: {e}")
            raise

    async def get_user_by_username(self, username: str) -> Optional[dict]:
        """Получить пользователя по username."""
        try:
            user = await self.users.find_one({"username": username})
            if not user:
                return None
            return {
                "id": user["id"],
                "username": user.get("username"),
                "first_name": user.get("first_name", ""),
                "last_name": user.get("last_name"),
                "is_banned": user.get("is_banned", False),
            }
        except Exception as e:
            logger.error(f"Error in get_user_by_username for username {username}: {e}")
            return None

    async def get_random_user(self) -> Optional[dict]:
        """Получить случайного пользователя."""
        try:
            # Note: This is inefficient for large collections, but okay for now.
            count = await self.users.count_documents({})
            if count == 0:
                return None
            import random
            skip = random.randint(0, count - 1)
            user = await self.users.find().skip(skip).limit(1).next()
            return {
                "id": user["id"],
                "username": user.get("username"),
                "first_name": user.get("first_name", ""),
                "last_name": user.get("last_name"),
            }
        except Exception as e:
            logger.error(f"Error in get_random_user: {e}")
            return None

    async def process_referral(self, user_id: int, referrer_id: int) -> dict:
        """Обработать реферальную систему."""
        from src.services.referral_economy import bind
        return await bind(self.mongo_client, user_id, referrer_id)

    # We'll implement the rest of the methods as needed, but for now, we'll stub them out
    # to avoid breaking the bot. We'll fill them in later.

    async def get_active_users(self, since_hours: int = 720, limit: int = 10000) -> List[dict]:
        """Получить активных пользователей."""
        try:
            # TODO: Implement
            return []
        except Exception as e:
            logger.error(f"Error in get_active_users: {e}")
            return []

    async def get_top_by_xp(self, limit: int = 10) -> List[dict]:
        """Топ по XP (кэшируется на короткий TTL)."""
        async def load():
            cursor = self.users.find().sort("xp", -1).limit(limit)
            users = []
            async for user in cursor:
                users.append({
                    "user_id": user["id"],
                    "username": user.get("username") or user.get("first_name") or f"User {user['id']}",
                    "xp": user["xp"],
                    "level": self.level_service.get_level(user["xp"]),
                })
            return users
        return await self._cached_top('xp', limit, load, on_error=[])

    async def get_top_by_coins(self, limit: int = 10) -> List[dict]:
        """Топ по монетам (кэшируется на короткий TTL)."""
        async def load():
            cursor = self.users.find().sort("coins", -1).limit(limit)
            users = []
            async for user in cursor:
                users.append({
                    "user_id": user["id"],
                    "username": user.get("username") or user.get("first_name") or f"User {user['id']}",
                    "coins": user["coins"],
                })
            return users
        return await self._cached_top('coins', limit, load, on_error=[])

    async def get_top_by_messages(self, limit: int = 10) -> List[dict]:
        """Топ по сообщениям (кэшируется на короткий TTL)."""
        async def load():
            cursor = self.users.find().sort("messages_count", -1).limit(limit)
            users = []
            async for user in cursor:
                users.append({
                    "user_id": user["id"],
                    "username": user.get("username") or user.get("first_name") or f"User {user['id']}",
                    "messages": user["messages_count"],
                })
            return users
        return await self._cached_top('messages', limit, load, on_error=[])

    async def get_top_by_tickets(self, limit: int = 10) -> List[dict]:
        """Топ по билетам (кэшируется на короткий TTL)."""
        async def load():
            # We'll need to aggregate. Only count non-burned (active) tickets.
            pipeline = [
                {"$match": active_ticket_filter()},
                {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
                {"$sort": {"count": -1, "_id": 1}},
                {"$limit": limit},
                {"$lookup": {
                    "from": "users",
                    "localField": "_id",
                    "foreignField": "id",
                    "as": "user"
                }},
                {"$unwind": "$user"}
            ]
            cursor = self.tickets.aggregate(pipeline)
            tops = []
            async for doc in cursor:
                user = doc["user"]
                tops.append({
                    "user_id": user["id"],
                    "username": user.get("username") or user.get("first_name") or f"User {user['id']}",
                    "tickets": doc["count"],
                })
            return tops
        return await self._cached_top('tickets', limit, load, on_error=[])

    async def get_ticket_holders_paginated(self, page: int = 0, page_size: int = 20) -> dict:
        """Пагинированный список держателей билетов (без кэша)."""
        try:
            # First, get the count of distinct users with active tickets for pagination
            total_pipeline = [
                {"$match": active_ticket_filter()},
                {"$group": {"_id": "$user_id"}},
                {"$count": "total"}
            ]
            total_cursor = self.tickets.aggregate(total_pipeline)
            total_result = await total_cursor.to_list(length=1)
            total = total_result[0]["total"] if total_result else 0

            # Then get the paginated list of users with their active ticket counts
            pipeline = [
                {"$match": active_ticket_filter()},
                {"$group": {"_id": "$user_id", "ticket_count": {"$sum": 1}}},
                {"$sort": {"ticket_count": -1, "_id": 1}},  # Stable pagination for ties
                {"$skip": page * page_size},
                {"$limit": page_size},
                {"$lookup": {
                    "from": "users",
                    "localField": "_id",
                    "foreignField": "id",
                    "as": "user_info"
                }}
            ]

            cursor = self.tickets.aggregate(pipeline)
            items = []

            async for doc in cursor:
                user_info = doc.get("user_info", [])
                user = user_info[0] if user_info else None

                username = "Unknown User"
                if user:
                    username = user.get("username") or user.get("first_name") or f"User {user.get('id', doc['_id'])}"
                else:
                    username = f"User {doc['_id']}"

                items.append({
                    "user_id": doc["_id"],
                    "username": username,
                    "tickets": doc["ticket_count"]
                })

            return {"items": items, "total": total}
        except Exception as e:
            logger.error(f"Error in get_ticket_holders_paginated: {e}")
            return {"items": [], "total": 0}

    async def get_top_by_streak(self, limit: int = 10) -> List[dict]:
        """Топ по страйку (кэшируется на короткий TTL)."""
        async def load():
            cursor = self.users.find().sort("daily_streak", -1).limit(limit)
            users = []
            async for user in cursor:
                users.append({
                    "user_id": user["id"],
                    "username": user.get("username") or user.get("first_name") or f"User {user['id']}",
                    "streak": user["daily_streak"],
                })
            return users
        return await self._cached_top('streak', limit, load, on_error=[])

    async def get_katana_position(self, user_id: int) -> Optional[dict]:
        """Live ordinal position, using the same ordering as /topkatana.

        Return no rank on DB errors; never confuse an unavailable count with #1.
        Reads only, no economy writes or in-memory leaderboard download.
        """
        try:
            user = await self.users.find_one(
                {'id': user_id, 'has_katana': True}, {'id': 1, 'katana_length': 1}, max_time_ms=1500)
            if not user:
                return None
            # Compare Mongo's own field ordering, including legacy missing/null
            # lengths, exactly as used by the sorted leaderboard.
            rows = await self.users.aggregate([
                {'$match': {'has_katana': True}},
                {'$group': {'_id': None, 'total': {'$sum': 1}, 'ahead': {'$sum': {
                    '$cond': [{'$or': [
                        {'$gt': [{'$ifNull': ['$katana_length', None]}, user.get('katana_length')]},
                        {'$and': [
                            {'$eq': [{'$ifNull': ['$katana_length', None]}, user.get('katana_length')]},
                            {'$lt': ['$id', user_id]},
                        ]},
                    ]}, 1, 0]}}}},
            ], maxTimeMS=1500).to_list(length=1)
            if not rows:
                return None
            return {'rank': rows[0]['ahead'] + 1, 'total': rows[0]['total'],
                    'length': user.get('katana_length') or 0.0}
        except Exception:
            logger.warning('Katana position unavailable', exc_info=True)
            return None

    async def get_top_by_katana(self, limit: int = 10, offset: int = 0) -> dict:
        """Топ по длине катаны (кэшируется на короткий TTL)."""
        async def load():
            cursor = self.users.find({"has_katana": True}).sort([("katana_length", -1), ("id", 1)]).skip(offset).limit(limit)
            items = []
            total = await self.users.count_documents({"has_katana": True})
            async for user in cursor:
                items.append({
                    "user_id": user["id"],
                    "username": user.get("username") or user.get("first_name") or f"User {user['id']}",
                    "katana_length": user.get("katana_length", 0.0),
                })
            return {"items": items, "total": total}
        return await self._cached_top('katana', limit, load,
                                      on_error={"items": [], "total": 0}, offset=offset)

    async def get_all_for_broadcast(self) -> List[int]:
        """Получить ID всех пользователей для рассылки."""
        try:
            cursor = self.users.find({"can_receive_broadcast": True}, {"id": 1})
            ids = []
            async for doc in cursor:
                ids.append(doc["id"])
            return ids
        except Exception as e:
            logger.error(f"Error in get_all_for_broadcast: {e}")
            return []

    async def admin_add_katana(self, user_id: int, length: float, admin_id: int) -> dict:
        """Админ: выдать катану."""
        try:
            user = await self.users.find_one({"id": user_id})
            if not user:
                return {"success": False, "error": "Пользователь не найден"}

            await self.users.update_one(
                {"id": user_id},
                {"$set": {"has_katana": True, "katana_length": length}}
            )
            # TODO: Add transaction log

            return {"success": True}
        except Exception as e:
            logger.error(f"Error in admin_add_katana: {e}")
            return {"success": False, "error": str(e)}