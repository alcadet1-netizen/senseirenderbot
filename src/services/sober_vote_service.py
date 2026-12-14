"""Голосование «сенсей вытрезвитель»: гонка до 5 голосов за и против.

Правила (по запросу):
- первый набравший 5 голосов побеждает: «за» отправляет игрока в
  вытрезвитель на 5 часов (его сообщения удаляются тем же механизмом,
  что и /senseimuteon), «против» запрещает начинать против него
  голосование ещё час;
- каждый участник голосует один раз, сам участник голосовать не может.

Free tier (Render + Mongo M0): активное голосование живёт in-memory —
ни одной записи в Mongo, пока идёт голосование. Персистентно только то,
что обязано пережить рестарт: кулдаун — одно поле на уже существующем
документе игрока (один $set, без апсерта и без новой коллекции), а
вытрезвитель — существующая коллекция muted_users с её индексом, ровно
тот же путь, что и /senseimuteon. Новых фоновых задач нет: устаревание
голосования проверяется лениво при следующем обращении.
"""
from __future__ import annotations

import html
import logging
import math
import re
import time
from datetime import UTC, datetime, timedelta

from src.core.visuals import Visuals

logger = logging.getLogger(__name__)

VOTES_REQUIRED = 5
SOBER_HOURS = 5
COOLDOWN_HOURS = 1
VOTE_TTL_SECONDS = 30 * 60
COOLDOWN_FIELD = "sober_vote_cooldown_until"
SOBER_CALLBACK_PREFIX = "sober:"

# chat_id -> активное голосование (in-memory, одно на чат).
_ACTIVE: dict[int, dict] = {}
# Запасной кулдаун для игроков без документа в users (in-memory).
_COOLDOWN: dict[int, float] = {}

SOBER_PATTERN = re.compile(
    r"^(?:сенсей|сэнсей|сэнсэй|sensei)\s+вытрезвитель"
    r"(?:\s+@([A-Za-z0-9_]{4,32}))?\s*$",
    re.IGNORECASE,
)


def reset_state() -> None:
    """Очистка in-memory состояния (тесты)."""
    _ACTIVE.clear()
    _COOLDOWN.clear()


def _is_expired(vote: dict) -> bool:
    return time.time() - float(vote.get("created", 0)) > VOTE_TTL_SECONDS


def _cooldown_until(user: dict) -> float:
    raw = user.get(COOLDOWN_FIELD)
    if isinstance(raw, datetime):
        return raw.timestamp()
    try:
        return float(raw or 0)
    except (TypeError, ValueError):
        return 0.0


def vote_keyboard():
    """Кнопки голосования; подписи — обычный текст (Bot API без entities)."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👍 За", callback_data=f"{SOBER_CALLBACK_PREFIX}y"),
        InlineKeyboardButton(text="👎 Против", callback_data=f"{SOBER_CALLBACK_PREFIX}n"),
    ]])


def _premium(text: str) -> str:
    """HTML с премиум-эмодзи 🗳 (случайный id из набора уведомлений)."""
    return Visuals.premiumize(text)


def announcement_text(target_name: str) -> str:
    safe = html.escape(target_name)
    return _premium(
        f"🗳 Голосование за вытрезвитель: {safe}\n"
        f"За — 0/{VOTES_REQUIRED} · Против — 0/{VOTES_REQUIRED}\n"
        f"Голосовать может каждый, кроме {safe}."
    )


def progress_text(target_name: str, counts: dict) -> str:
    safe = html.escape(target_name)
    return _premium(
        f"🗳 Голосование за вытрезвитель: {safe}\n"
        f"За — {counts['for']}/{VOTES_REQUIRED} · "
        f"Против — {counts['against']}/{VOTES_REQUIRED}"
    )


def result_text(resolved: str, target_name: str) -> str:
    safe = html.escape(target_name)
    if resolved == "for":
        return _premium(
            f"🗳 {safe} — в вытрезвителе на {SOBER_HOURS} часов.\n"
            "Его сообщения, картинки и стикеры будут удаляться."
        )
    return _premium(
        f"🗳 Голосование за вытрезвитель: {safe} — не прошло.\n"
        f"Против — {VOTES_REQUIRED}/{VOTES_REQUIRED}. "
        f"Ещё час {safe} нельзя отправлять на голосование."
    )


class SoberVoteService:
    def __init__(self, container):
        self.container = container
        self.db = container.mongo_client.database
        self.users = self.db.users
        self.moderation = container.moderation_service

    async def find_by_username(self, username: str):
        """Единственное совпадение в users; иначе None (как в мьюте по нику)."""
        pattern = {"username": {
            "$regex": "^" + re.escape(username) + "$", "$options": "i"}}
        rows = []
        async for row in self.users.find(pattern):
            rows.append(row)
            if len(rows) > 1:
                break
        return rows[0] if len(rows) == 1 else None

    async def start(self, chat_id: int, initiator_id: int, *,
                    target_id: int | None = None,
                    target_name: str | None = None,
                    username: str | None = None) -> dict:
        existing = _ACTIVE.get(chat_id)
        if existing and not _is_expired(existing):
            return {"ok": False, "error": "В чате уже идёт голосование."}
        if existing:
            _ACTIVE.pop(chat_id, None)

        if target_id is None:
            if not username:
                return {"ok": False, "error": "Укажи игрока."}
            row = await self.find_by_username(username)
            if not row:
                return {"ok": False, "error":
                        "Игрок не найден. Ответь командой на его сообщение."}
            if row.get("is_bot"):
                return {"ok": False, "error": "Бота нельзя отправлять на голосование."}
            target_id = int(row["id"])
            target_name = (row.get("first_name") or row.get("username")
                           or f"@{username}")

        if target_id == initiator_id:
            return {"ok": False, "error": "Себя нельзя отправлять на голосование."}
        if await self.moderation.is_muted(target_id):
            return {"ok": False, "error":
                    f"{target_name} уже в вытрезвителе."}

        user = await self.users.find_one({"id": target_id}) or {}
        until = max(_cooldown_until(user), _COOLDOWN.get(target_id, 0.0))
        if until > time.time():
            minutes = max(1, math.ceil(until - time.time()) // 60)
            return {"ok": False, "error":
                    f"Перерыв: против {target_name} нельзя голосовать "
                    f"ещё {minutes} мин."}

        _ACTIVE[chat_id] = {
            "chat_id": chat_id,
            "target_id": target_id,
            "target_name": target_name,
            "initiator_id": initiator_id,
            "created": time.time(),
            "message_id": None,
            "votes_for": set(),
            "votes_against": set(),
        }
        return {"ok": True, "target_id": target_id, "target_name": target_name}

    def attach_message(self, chat_id: int, message_id: int) -> None:
        vote = _ACTIVE.get(chat_id)
        if vote:
            vote["message_id"] = message_id

    async def cast(self, chat_id: int, voter_id: int, side: str) -> dict:
        """Принять голос. Мутация состояния — до первого await, чтобы два
        одновременных клика не обработались вперемешку на event loop."""
        vote = _ACTIVE.get(chat_id)
        if not vote or _is_expired(vote):
            _ACTIVE.pop(chat_id, None)
            return {"ok": False, "code": "stale", "error":
                    "Голосование уже завершено или устарело."}
        if voter_id == vote["target_id"]:
            return {"ok": False, "code": "target", "error":
                    "Ты — участник голосования и голосовать не можешь."}
        if voter_id in vote["votes_for"] or voter_id in vote["votes_against"]:
            return {"ok": False, "code": "voted", "error":
                    "Ты уже голосовал в этом голосовании."}

        if side == "for":
            vote["votes_for"].add(voter_id)
        else:
            vote["votes_against"].add(voter_id)
        counts = {"for": len(vote["votes_for"]),
                  "against": len(vote["votes_against"])}
        resolved = None
        if counts[side] >= VOTES_REQUIRED:
            resolved = side
            _ACTIVE.pop(chat_id, None)

        result = {"ok": True, "counts": counts, "resolved": resolved,
                  "target_id": vote["target_id"],
                  "target_name": vote["target_name"]}
        # Побочные эффекты — после фиксации результата, до ответа игроку.
        if resolved == "against":
            await self._apply_cooldown(vote["target_id"])
        elif resolved == "for":
            await self._apply_sober(vote["target_id"], vote["initiator_id"])
        return result

    async def _apply_cooldown(self, target_id: int) -> None:
        until = time.time() + COOLDOWN_HOURS * 3600
        _COOLDOWN[target_id] = until
        try:
            # Одно поле на существующем документе; апсерта нет, чтобы не
            # создавать полу-документы игроков, ещё не открывавших бота.
            await self.users.update_one(
                {"id": target_id},
                {"$set": {COOLDOWN_FIELD:
                          datetime.fromtimestamp(until, tz=UTC)}})
        except Exception:
            logger.warning("Sober vote cooldown persist failed user=%s",
                           target_id, exc_info=True)

    async def _apply_sober(self, target_id: int, initiator_id: int) -> None:
        until = datetime.now(UTC) + timedelta(hours=SOBER_HOURS)
        try:
            result = await self.moderation.mute_user(
                target_id, muted_by=initiator_id,
                reason="Вытрезвитель", until=until)
            if not result.get("success"):
                logger.info("Sober mute skipped user=%s: %s",
                            target_id, result.get("error"))
        except Exception:
            # Голосование уже решено; мьют повторим при следующем случае.
            logger.warning("Sober mute failed user=%s", target_id,
                           exc_info=True)
