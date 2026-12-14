"""Голосование «сенсей вытрезвитель»: гонка до 5 голосов за и против.

Правила (по запросу):
- голосование идёт реакциями на одно сообщение-уведомление: 👍 — «за»,
  👎 — «против»; бот считает реакции и принимает решение;
- первый набравший 5 голосов побеждает: «за» отправляет игрока в
  вытрезвитель на 5 часов (его сообщения удаляются тем же механизмом,
  что и /senseimuteon), «против» запрещает начинать против него
  голосование ещё час;
- участник голосует своим текущим состоянием реакции (переключение
  переносит голос, снятие реакции снимает голос), сам участник
  голосовать не может — его реакции не считаются.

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
import random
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

# Смешные фразы для шапки уведомления (по запросу).
FUNNY_PHRASES: tuple[str, ...] = (
    "этому телу пора спать",
    "у этого тела нет тормозов",
    "этот организм объявил себя выходным",
    "тело просит эвакуацию по домам",
    "в этом теле закончился трезвый разум",
    "планы на вечер закончились раньше тела",
    "организм подал заявление на подзарядку",
    "хозяин тела снова вышел на связь без связи",
    "внутри работает только ночная смена",
    "тело отправлено на техобслуживание",
)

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


def peek_vote(chat_id: int) -> dict | None:
    """Окно голосования чата без снятия: устаревание обрабатывает
    apply_reaction (чтобы показать «время вышло») и start (prune)."""
    return _ACTIVE.get(chat_id)


def side_from_reaction(reactions) -> str | None:
    """👍 -> 'for', 👎 -> 'against', иначе None (кастом-эмодзи не считаем)."""
    for item in reactions or []:
        emoji = getattr(item, "emoji", None)
        if emoji == "👍":
            return "for"
        if emoji == "👎":
            return "against"
    return None


def _premium(text: str) -> str:
    """HTML с премиум-эмодзи 🗳 (случайный id из набора уведомлений)."""
    return Visuals.premiumize(text)


def timer_text(created: float, now: float | None = None) -> str:
    """Понятный отсчёт до конца голосования (относительное время:

    часовые пояса чатов различаются, абсолютные часы соврали бы)."""
    now = time.time() if now is None else now
    left = created + VOTE_TTL_SECONDS - now
    if left <= 0:
        return "⏳ Время вышло"
    if left < 60:
        return "⏳ Конец голосования через меньше минуты"
    return f"⏳ Конец голосования через ~{math.ceil(left / 60)} мин"


def announcement_text(target_name: str, phrase: str, created: float) -> str:
    safe = html.escape(target_name)
    return _premium(
        f"🗳 {html.escape(phrase)}: {safe}\n"
        f"За — 0/{VOTES_REQUIRED} · Против — 0/{VOTES_REQUIRED}\n"
        f"{timer_text(created)}\n"
        f"Голосуй реакциями: 👍 — за, 👎 — против. "
        f"{safe} не голосует."
    )


def progress_text(target_name: str, counts: dict, phrase: str,
                  created: float) -> str:
    safe = html.escape(target_name)
    return _premium(
        f"🗳 {html.escape(phrase)}: {safe}\n"
        f"За — {counts['for']}/{VOTES_REQUIRED} · "
        f"Против — {counts['against']}/{VOTES_REQUIRED}\n"
        f"{timer_text(created)}\n"
        f"Голосуй реакциями: 👍 — за, 👎 — против."
    )


def expired_text(target_name: str, counts: dict, phrase: str) -> str:
    """Окно закрыто по времени: первая реакция после TTL показывает итог."""
    safe = html.escape(target_name)
    return _premium(
        f"⏳ Время вышло — голосование закрыто\n"
        f"🗳 {html.escape(phrase)}: {safe}\n"
        f"За — {counts['for']}/{VOTES_REQUIRED} · "
        f"Против — {counts['against']}/{VOTES_REQUIRED}"
    )


def result_text(resolved: str, target_name: str, counts: dict,
                phrase: str) -> str:
    safe = html.escape(target_name)
    head = _premium(
        f"🗳 {html.escape(phrase)}: {safe}\n"
        f"За — {counts['for']}/{VOTES_REQUIRED} · "
        f"Против — {counts['against']}/{VOTES_REQUIRED}")
    if resolved == "for":
        return head + (
            f"\n✅ {safe} — в вытрезвителе на {SOBER_HOURS} часов. "
            "Его сообщения, картинки и стикеры будут удаляться.")
    return head + (
        f"\n❌ Голосование не прошло. Ещё час {safe} нельзя "
        "отправлять на голосование.")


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
        # Ленивый prune: просроченные окна не живут дольше TTL.
        now = time.time()
        for key in [k for k, v in _ACTIVE.items()
                    if now - float(v.get("created", 0)) > VOTE_TTL_SECONDS]:
            _ACTIVE.pop(key, None)
        if _ACTIVE.get(chat_id):
            return {"ok": False, "error": "В чате уже идёт голосование."}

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
            "created": now,
            "message_id": None,
            "phrase": random.choice(FUNNY_PHRASES),
            "votes_for": set(),
            "votes_against": set(),
        }
        return {"ok": True, "target_id": target_id,
                "target_name": target_name, "created": now,
                "phrase": _ACTIVE[chat_id]["phrase"]}

    def attach_message(self, chat_id: int, message_id: int) -> None:
        vote = _ACTIVE.get(chat_id)
        if vote:
            vote["message_id"] = message_id

    async def apply_reaction(self, chat_id: int, message_id: int, *,
                             user, reactions) -> dict:
        """Счесть реакцию пользователя по текущему состоянию сообщения.

        Мутация — до первого await, чтобы два одновременных обновления не
        обработались вперемешку на event loop. Состояние реакции
        авторитетно: переключение переносит голос, снятие — снимает.
        """
        vote = _ACTIVE.get(chat_id)
        if vote is not None and \
                time.time() - float(vote.get("created", 0)) > VOTE_TTL_SECONDS:
            # Просроченное окно закрывается визуально: первая реакция
            # после TTL показывает «время вышло» и снимает окно.
            _ACTIVE.pop(chat_id, None)
            if vote.get("message_id") == message_id:
                return {"ok": False, "code": "expired",
                        "counts": {"for": len(vote["votes_for"]),
                                   "against": len(vote["votes_against"])},
                        "phrase": vote["phrase"],
                        "target_id": vote["target_id"],
                        "target_name": vote["target_name"]}
            return {"ok": False, "code": "stale"}
        if vote is None or vote.get("message_id") != message_id:
            return {"ok": False, "code": "stale"}
        if user is None or getattr(user, "is_bot", False):
            # Анонимальные реакции и боты не участвуют.
            return {"ok": False, "code": "ignored"}
        if user.id == vote["target_id"]:
            # Реакция цели видна в чате, но в подсчёт не идёт.
            return {"ok": False, "code": "target"}

        side = side_from_reaction(reactions)
        before = (user.id in vote["votes_for"],
                  user.id in vote["votes_against"])
        # Одна реакция у пользователя: сначала убираем из обоих наборов.
        vote["votes_for"].discard(user.id)
        vote["votes_against"].discard(user.id)
        if side == "for":
            vote["votes_for"].add(user.id)
        elif side == "against":
            vote["votes_against"].add(user.id)
        after = (user.id in vote["votes_for"],
                 user.id in vote["votes_against"])
        counts = {"for": len(vote["votes_for"]),
                  "against": len(vote["votes_against"])}
        # Пустая/чужая реакция (❤️ и т.п.) не меняет состав — не редактируем.
        changed = before != after
        resolved = None
        if counts["for"] >= VOTES_REQUIRED:
            resolved = "for"
        elif counts["against"] >= VOTES_REQUIRED:
            resolved = "against"
        if resolved:
            _ACTIVE.pop(chat_id, None)

        result = {"ok": True, "changed": changed, "counts": counts,
                  "resolved": resolved, "phrase": vote["phrase"],
                  "created": vote["created"],
                  "target_id": vote["target_id"],
                  "target_name": vote["target_name"]}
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


def _cooldown_until(user: dict) -> float:
    raw = user.get(COOLDOWN_FIELD)
    if isinstance(raw, datetime):
        return raw.timestamp()
    try:
        return float(raw or 0)
    except (TypeError, ValueError):
        return 0.0
