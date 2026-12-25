"""Капча на входе в личку бота.

Новый игрок, который впервые пишет боту в личку, сначала проходит капчу:
бот просит поставить конкретную реакцию на своё сообщение, игрок ставит её
и нажимает кнопку «я поставил». Бот проверяет реакцию и открывает доступ.

Почему реакция, а не текст: боты-спамеры умеют читать и отвечать на текст,
но поставить реакцию на конкретное сообщение — действие, привязанное к
живому клиенту. Это не защита от человека-спамера, но отсекает автопостинг.

Проверка идёт двумя путями:

* обновление ``message_reaction`` — если Telegram его доставляет;
* кнопка «я поставил» — сверяет сохранённое обновление. По документации
  Bot API обновление реакции доставляется боту-администратору чата; для
  личных чатов администратора не существует, и официальная семантика
  ``updateBotMessageReaction`` отдаёт боту именно реакцию собеседника,
  но гарантировать доставку во всех случаях нельзя. Поэтому кнопка
  подстраховывает путь обновления: она читает то, что успело записаться,
  и честно просит поставить реакцию ещё раз, если не пришло ничего.

Состояние живёт в Mongo, поэтому переживает перезапуск бота и работает
при нескольких воркерах.
"""

from __future__ import annotations

import logging
import random
import secrets
import time
from datetime import datetime, timezone
from typing import Optional

from src.infra.mongo.client import MongoClient

logger = logging.getLogger(__name__)

# Эмодзи, которые Telegram разрешает ставить как обычную реакцию. Бот не
# может использовать кастомные или платные, поэтому набор фиксирован.
CAPTCHA_REACTIONS = ("👍", "🔥", "🎉", "❤️", "⚡", "👏", "🤝", "💯")

# Сколько живёт одна попытка. После истечения нужен новый запрос капчи.
CAPTCHA_TTL_SECONDS = 3 * 60

# Селекторы текстовой/эмодзи-презентации. Сервер Telegram хранит реакции в
# голой форме: «❤️» из выбора приходит обратно как «❤» (U+2764 без U+FE0F),
# а «⚡» может вернуться как «⚡️» (U+26A1 с U+FE0F) — сравнение побайтно
# отвергало правильно поставленную реакцию. Поэтому все сравнения делаем
# после нормализации: селекторы презентации срезаем с обеих сторон.
_PRESENTATION_SELECTORS = ("\ufe0f", "\ufe0e")


def normalize_reaction(emoji) -> str:
    """Приводит эмодзи реакции к серверной (каноничной) форме.

    Убирает селекторы презентации U+FE0F/U+FE0E: Telegram их не хранит,
    а в нашем пуле «❤️» записан с U+FE0F ради отрисовки. ZWJ-последовательности
    не трогаем — срез селекторов их не разрушает.
    """
    if not emoji:
        return ""
    value = str(emoji)
    for selector in _PRESENTATION_SELECTORS:
        value = value.replace(selector, "")
    return value.strip()


# Сколько раз можно ошибиться, прежде чем капча перестанет приниматься.
MAX_ATTEMPTS = 5

STATUS_PENDING = "pending"
STATUS_PASSED = "passed"
STATUS_FAILED = "failed"


class CaptchaService:
    """Проверка «поставь реакцию» с хранением состояния в MongoDB."""

    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client
        self.db = mongo_client.database
        # Один документ на пользователя: текущее состояние прохождения.
        self.collection = self.db.captcha_states
        # Уникальный индекс не даёт создать две капчи одному игроку.
        # TTL висит на отдельном поле попытки, а не на самой записи: иначе
        # Mongo удалил бы и «прошёл», и человек снова попадал бы в капчу.
        try:
            self.collection.create_index("user_id", unique=True)
            self.collection.create_index("expires_at_ttl", expireAfterSeconds=0)
        except Exception as exc:  # pragma: no cover - индекс уже есть
            logger.debug("Captcha indexes: %s", exc)

    # ------------------------------------------------------------------
    # Состояние
    # ------------------------------------------------------------------

    async def get_state(self, user_id: int) -> Optional[dict]:
        try:
            return await self.collection.find_one({"user_id": int(user_id)})
        except Exception as exc:
            logger.warning("Unable to read captcha state for %s: %s", user_id, exc)
            return None

    async def is_passed(self, user_id: int) -> bool:
        """Проходил ли игрок капчу раньше.

        Ошибка чтения трактуется как «проходил»: недоступная база не должна
        запирать живых игроков в капче.
        """
        state = await self.get_state(user_id)
        if state is None:
            return False
        return state.get("status") == STATUS_PASSED

    async def issue(self, user_id: int, *, keep_active: bool = False) -> dict:
        """Создаёт новую попытку и возвращает её параметры.

        ``keep_active=True`` возвращает уже выданную действующую капчу вместо
        новой. Без этого каждое сообщение игрока перевыдавало капчу с другой
        реакцией, и кнопка на предыдущем сообщении тут же становилась
        недействительной: человек ставил одну реакцию, а проверялась другая.
        """
        if keep_active:
            existing = await self.get_state(user_id)
            if (
                existing
                and existing.get("status") == STATUS_PENDING
                and not self._is_expired(existing)
                and existing.get("reaction")
            ):
                return existing

        reaction = random.choice(CAPTCHA_REACTIONS)
        now = int(time.time())
        state = {
            "user_id": int(user_id),
            "reaction": reaction,
            "status": STATUS_PENDING,
            "attempts": 0,
            "nonce": secrets.token_hex(8),
            "created_at": now,
            "expires_at": now + CAPTCHA_TTL_SECONDS,
            # Дублирует expires_at для TTL-индекса: Mongo не умеет выражать
            # «удали, когда истекло» через вычисляемое поле.
            "expires_at_ttl": datetime.fromtimestamp(
                now + CAPTCHA_TTL_SECONDS, tz=timezone.utc
            ),
            "message_id": None,
            # Новая попытка начинается с чистого листа: ``$set`` не трогает
            # отсутствующие поля, и без этого seen_* прошлой попытки
            # переживали перевыдачу — при совпадении эмодзи кнопка могла
            # засчитать реакцию, которую игрок ставил на старую попытку.
            "seen_reactions": [],
            "seen_message_id": None,
            "seen_at": None,
        }
        await self.collection.update_one(
            {"user_id": int(user_id)}, {"$set": state}, upsert=True
        )
        return state

    async def attach_message(self, user_id: int, message_id: int) -> None:
        """Запоминает сообщение с капчей, чтобы проверять реакцию на него."""
        try:
            await self.collection.update_one(
                {"user_id": int(user_id)}, {"$set": {"message_id": int(message_id)}}
            )
        except Exception as exc:
            logger.debug("Unable to store captcha message id: %s", exc)

    async def record_reaction(self, user_id: int, message_id: int, reactions) -> None:
        """Запоминает реакции из обновления Telegram для проверки кнопкой.

        Bot API не отдаёт реакции сообщения запросом, поэтому единственный
        надёжный источник — само обновление ``message_reaction``. Кнопка потом
        читает то, что здесь записано.
        """
        items = []
        for item in reactions or ():
            emoji = item.get("emoji") if isinstance(item, dict) else getattr(item, "emoji", None)
            # Храним нормализованную форму: кнопка потом сравнивает с
            # отображаемым эмодзи из пула, а серверный «❤» без U+FE0F
            # иначе никогда бы не совпал с «❤️».
            normalized = normalize_reaction(emoji)
            if normalized:
                items.append(normalized)
        try:
            await self.collection.update_one(
                {"user_id": int(user_id)},
                {"$set": {
                    "seen_message_id": int(message_id),
                    "seen_reactions": items,
                    "seen_at": int(time.time()),
                }},
            )
        except Exception as exc:
            logger.debug("Unable to record reaction for %s: %s", user_id, exc)

    async def mark_passed(self, user_id: int) -> None:
        await self.collection.update_one(
            {"user_id": int(user_id)},
            {
                "$set": {
                    "status": STATUS_PASSED,
                    "reaction": None,
                    "passed_at": datetime.now(timezone.utc),
                    "expires_at": None,
                    "expires_at_ttl": None,
                }
            },
            upsert=True,
        )

    async def register_failure(self, user_id: int) -> int:
        """Считает неудачную попытку; возвращает новое число промахов."""
        result = await self.collection.find_one_and_update(
            {"user_id": int(user_id)},
            {"$inc": {"attempts": 1}},
            upsert=True,
            return_document=True,
        )
        attempts = int((result or {}).get("attempts") or 0)
        if attempts >= MAX_ATTEMPTS:
            await self.block_until_ttl(user_id)
        return attempts

    async def block_until_ttl(self, user_id: int) -> None:
        """Блокировка с ограниченным сроком, а не навсегда.

        Раньше после пяти промахов статус оставался ``failed`` без срока, и
        снять его могла только новая капча. Если игрок закрывал бота, он
        оставался заблокированным. Теперь блокировка живёт столько же,
        сколько обычная попытка.
        """
        now = int(time.time())
        await self.collection.update_one(
            {"user_id": int(user_id)},
            {"$set": {
                "status": STATUS_FAILED,
                "expires_at": now + CAPTCHA_TTL_SECONDS,
                "expires_at_ttl": datetime.fromtimestamp(
                    now + CAPTCHA_TTL_SECONDS, tz=timezone.utc
                ),
            }},
            upsert=True,
        )

    async def save_pending_start_args(self, user_id: int, args: str) -> None:
        """Запоминает аргументы /start, пришедшие до прохождения капчи.

        Без этого переход по реферальной ссылке или чеку от нового игрока
        пропадал: капча съедала /start ref_123, и приглашение терялось.
        """
        if not args:
            return
        try:
            await self.collection.update_one(
                {"user_id": int(user_id)}, {"$set": {"pending_start_args": args}}
            )
        except Exception as exc:
            logger.debug("Unable to store pending start args: %s", exc)

    async def pop_pending_start_args(self, user_id: int) -> Optional[str]:
        """Отдаёт и очищает отложенные аргументы /start."""
        state = await self.get_state(user_id)
        args = (state or {}).get("pending_start_args")
        if not args:
            return None
        try:
            await self.collection.update_one(
                {"user_id": int(user_id)}, {"$unset": {"pending_start_args": ""}}
            )
        except Exception:
            pass
        return args

    async def reset(self, user_id: int) -> None:
        await self.collection.delete_one({"user_id": int(user_id)})

    # ------------------------------------------------------------------
    # Проверка
    # ------------------------------------------------------------------

    @staticmethod
    def _is_expired(state: dict) -> bool:
        expires_at = state.get("expires_at")
        if not expires_at:
            return False
        return int(time.time()) > int(expires_at)

    @staticmethod
    def reactions_contain(reactions, emoji: str) -> bool:
        """Есть ли нужная эмодзи среди реакций из обновления Telegram.

        ``reactions`` — список ReactionTypeEmoji/ReactionTypeCustomEmoji.
        Сравниваем по полю ``emoji`` в нормализованной форме, потому что
        pydantic-объекты aiogram и простые словари встречаются в равной
        мере, а сервер Telegram срезает селекторы презентации: ждём мы
        «❤️» (с U+FE0F), а приходит «❤» (без него).
        """
        expected = normalize_reaction(emoji)
        if not expected:
            return False
        for item in reactions or ():
            value = item.get("emoji") if isinstance(item, dict) else getattr(item, "emoji", None)
            if value and normalize_reaction(value) == expected:
                return True
        return False

    async def verify(
        self,
        user_id: int,
        *,
        new_reactions=None,
        message_id: Optional[int] = None,
        count_failure: bool = True,
    ) -> dict:
        """Проверяет, поставлена ли нужная реакция.

        ``new_reactions`` передаётся, когда пришло обновление от Telegram.
        Если путь через кнопку — реакций нет, и решение принимает вызывающий
        код, заглянув в состояние сообщения: эта функция тогда только читает
        ожидание и отвечает, чего именно ждёт бот.

        ``count_failure=False`` — промах уже учтён (его посчитало
        обновление ``message_reaction``): тогда кнопка не сжигает попытку
        второй раз, и счётчик у игрока не расходится с подсказкой.
        """
        state = await self.get_state(user_id)
        if state is None:
            return {"ok": False, "reason": "no_captcha"}
        if state.get("status") == STATUS_PASSED:
            return {"ok": True, "reason": "already"}
        blocked_forever = state.get("status") == STATUS_FAILED and not state.get("expires_at")
        if self._is_expired(state) or blocked_forever:
            return {"ok": False, "reason": "expired"}
        if state.get("status") == STATUS_FAILED:
            # Блокировка живёт до своего срока; пока он не вышел — отказ.
            return {"ok": False, "reason": "too_many"}

        if message_id is not None and state.get("message_id") not in (None, int(message_id)):
            # Реакция на чужое сообщение не считается.
            return {"ok": False, "reason": "wrong_message"}

        expected = state.get("reaction")
        if not expected:
            return {"ok": False, "reason": "no_captcha"}

        if new_reactions is not None and self.reactions_contain(new_reactions, expected):
            await self.mark_passed(user_id)
            return {"ok": True, "reason": "reaction"}

        if count_failure:
            attempts = await self.register_failure(user_id)
        else:
            # Промах уже посчитан обновлением — возвращаем текущий счёт.
            attempts = int(state.get("attempts") or 0)
        return {
            "ok": False,
            "reason": "wrong_reaction" if new_reactions is not None else "not_checked",
            "expected": expected,
            "attempts": attempts,
            "attempts_left": max(0, MAX_ATTEMPTS - attempts),
        }
