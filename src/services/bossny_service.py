"""🎄 Сезонные дары «Деда Хэшблейда» (/senseibossny).

Всё, что начисляет деньги/сундуки, — идемпотентно и транзакционно:
ключи строятся из battle_id + user_id + счётчика удара, поэтому повторная
обработка того же удара не задублирует выдачу. Основные выплаты боя
(фонд победы/штраф) остаются в boss_settlement_service.
"""
import asyncio
import logging
import random
import time
import uuid
from datetime import datetime, timezone

from pymongo import ReturnDocument

from src.core.visuals import Visuals

from src.core.constants import (
    BOSSNY_CHEST_CHANCE,
    GIFT_EMOJI_IDS,
    BOSSNY_CHEST_MAX,
    BOSSNY_COIN_CHANCE,
    BOSSNY_COIN_MAX,
    BOSSNY_COIN_MIN,
    BOSSNY_FREEZE_SECONDS,
    BOSSNY_GIFT_CHESTS_MAX,
    BOSSNY_GIFT_CHESTS_MIN,
    BOSSNY_GIFT_CHEST_CHANCE,
    BOSSNY_GIFT_KATANA_MAX,
    BOSSNY_GIFT_KATANA_MIN,
    BOSSNY_GIFT_LIFETIME,
    BOSSNY_GIFT_TICKET_CHANCE,
    BOSSNY_MIDNIGHT_CHESTS,
)
from src.services.hedgehog_service import GameError

logger = logging.getLogger(__name__)

GIFT_PHRASES = (
    "Из мешка Деда Хэшблейда выпал подарок:",
    "Дед Хэшблейд порылся в сумке и достал:",
    "За удар новогодней катаной Снегурочка передала:",
    "Мандарины кончились, зато нашлось:",
    "Хэшблейд подмигнул и уронил из рукава:",
)


def chest_word(amount: int) -> str:
    """1 сундук, 2–4 сундука, 5+ сундуков — русская плюрализация."""
    if amount % 10 == 1 and amount % 100 != 11:
        return "сундук"
    if amount % 10 in (2, 3, 4) and not 11 <= amount % 100 <= 14:
        return "сундука"
    return "сундуков"


def _battle_id(state: dict) -> str:
    return str(state.get("battle_id") or state.get("start_time"))


async def _grant_chests(container, user_id: int, amount: int, request_id: str) -> dict:
    """Сундуки Dojo (раздел CHANCE) — тот же механизм, что /addchance."""
    from src.services.dojo_daily_service import DojoDailyService

    service = DojoDailyService(container.mongo_client)
    # admin_id=0 — системная выдача режима, а не ручная выдача администратора.
    return await service.grant_admin_chests_by_id(user_id, amount, 0, request_id)


async def _credit_coin_bonus(container, user_id: int, amount: int, request_id: str) -> bool:
    """Coin-бонус из банка, транзакционно и идемпотентно (как settle_boss)."""
    from src.services.paid_hedgehog_service import PaidHedgehogService

    mongo = container.mongo_client

    async def work(tx):
        db = mongo.database
        if await db.transactions.find_one({"_id": request_id}, session=tx):
            return False  # повтор той же обработки — бонус уже начислен
        # Кредитуем только реальные монеты банка; нет средств — дара нет.
        debit = await db.bank.update_one(
            {"_id": "single", "coins": {"$gte": amount}},
            {"$inc": {"coins": -amount}}, session=tx)
        if debit.matched_count != 1:
            return False
        await db.users.update_one({"id": user_id}, {"$inc": {"coins": amount}}, session=tx)
        await db.transactions.insert_one(dict(
            _id=request_id, user_id=user_id, tx_type="bossny_bonus",
            coins_change=amount, created_at=datetime.now(timezone.utc)), session=tx)
        return True

    try:
        return await PaidHedgehogService(mongo).transaction(work)
    except Exception:
        # Удар уже засчитан: никогда не роняем боевой поток из-за подарка.
        logger.exception("bossny coin bonus failed user=%s", user_id)
        return False


async def apply_hit_extras(container, state: dict, user_id: int, hit_count: int) -> list:
    """Случайные дары за удар (не каждому): 1–3 сундука и/или Coin-бонус."""
    if not state.get("seasonal"):
        return []
    battle = _battle_id(state)
    lines = []
    if random.random() < BOSSNY_CHEST_CHANCE:
        amount = 1 + random.randint(0, BOSSNY_CHEST_MAX - 1)
        request_id = f"bossny:{battle}:{user_id}:{hit_count}:chest"
        try:
            await _grant_chests(container, user_id, amount, request_id)
            lines.append(f"{Visuals.random_gift_emoji()} {random.choice(GIFT_PHRASES)} "
                         f"+{amount} {chest_word(amount)} в CHANCE!")
        except GameError as exc:
            logger.warning("bossny chest gift skipped user=%s: %s", user_id, exc)
    if random.random() < BOSSNY_COIN_CHANCE:
        amount = random.randint(BOSSNY_COIN_MIN, BOSSNY_COIN_MAX)
        request_id = f"bossny:{battle}:{user_id}:{hit_count}:coin"
        if await _credit_coin_bonus(container, user_id, amount, request_id):
            lines.append(f"💰 Новогодний бонус: +{amount} Coin!")
    return lines


async def grant_midnight_gift(container, state: dict, user_id: int, hit_count: int) -> list:
    """Полночь («Бой курантов»): гарантированный подарок автору удара."""
    battle = _battle_id(state)
    freeze = BOSSNY_FREEZE_SECONDS
    header = ("🕛 <b>БОЙ КУРАНТОВ — С НОВЫМ ГОДОМ!</b>\n"
              f"{Visuals.random_cold_emoji()} Дед Хэшблейд скован праздничным волшебством: урон ×2 на {freeze} с!")
    request_id = f"bossny:{battle}:{user_id}:{hit_count}:midnight"
    try:
        await _grant_chests(container, user_id, BOSSNY_MIDNIGHT_CHESTS, request_id)
        return [f"{header}\n🎅 Подарок автору 12-го удара: "
                f"+{BOSSNY_MIDNIGHT_CHESTS} {chest_word(BOSSNY_MIDNIGHT_CHESTS)} в CHANCE!"]
    except GameError as exc:
        logger.warning("bossny midnight gift skipped user=%s: %s", user_id, exc)
        return [header]


# ═══ 🎄 «Подарок под ёлкой»: сообщение с кнопкой на 30 секунд ═══

GIFT_TEXT = (
    "🎄 <b>Подарок под ёлкой!</b>\n"
    "Дед Хэшблейд выронил свёрток с подарком.\n"
    "Первый, кто нажмёт кнопку, заберёт его!\n"
    f"⏳ {BOSSNY_GIFT_LIFETIME} секунд — потом подарок уплывёт."
)
GIFT_BUTTON_TEXT = "🎁 Забрать подарок"
CLAIMED_TEXT = "{emoji} Подарок забрал {mention}!"
EXPIRED_TEXT = "❄️ Подарок уплыл — никто не успел."
CLAIM_CALLBACK_PREFIX = "bossny_gift:"


def claimer_mention_plain(doc: dict) -> str:
    """Ник для alert-кнопок (plain text, без HTML)."""
    username = doc.get("claimed_username")
    if username:
        return f"@{username}"
    return doc.get("claimed_name") or "другой игрок"


def claimer_mention_html(doc: dict) -> str:
    """Ник для сообщений: @username или кликабельная ссылка на профиль."""
    username = doc.get("claimed_username")
    if username:
        return f"@{username}"
    name = Visuals.escape(doc.get("claimed_name") or "игрок")
    user_id = doc.get("claimed_by")
    if user_id:
        return f'<a href="tg://user?id={user_id}">{name}</a>'
    return name


def roll_gift_prize() -> tuple:
    """Приз подарка: билет / 1-2 сундука / +0.1-0.5 см к катане."""
    roll = random.random()
    if roll < BOSSNY_GIFT_TICKET_CHANCE:
        return ("ticket", 1)
    if roll < BOSSNY_GIFT_TICKET_CHANCE + BOSSNY_GIFT_CHEST_CHANCE:
        return ("chest", random.randint(BOSSNY_GIFT_CHESTS_MIN, BOSSNY_GIFT_CHESTS_MAX))
    return ("katana", round(random.uniform(BOSSNY_GIFT_KATANA_MIN, BOSSNY_GIFT_KATANA_MAX), 1))


async def _grant_gift_prize(container, user_id: int, prize: tuple, request_id: str) -> str:
    """Выдаёт приз; возвращает текст для игрока."""
    kind, value = prize
    if kind == "ticket":
        result = await container.lottery_service.admin_add_ticket(user_id, 0)
        if result.get("success"):
            return f"🎫 В подарке был билет <code>{result['ticket_code']}</code>!"
        logger.warning("bossny gift ticket failed user=%s: %s", user_id, result.get("error"))
        value, kind = 1, "chest"  # билет не вышел — сундук вместо билета
    if kind == "chest":
        await _grant_chests(container, user_id, value, request_id)
        return f"{Visuals.random_gift_emoji()} В подарке было {value} {chest_word(value)} в CHANCE!"
    # katana: растит только настоящую катану; без неё — сундук-замена.
    db = container.mongo_client.database
    updated = await db.users.update_one(
        {"id": user_id, "has_katana": True},
        {"$inc": {"katana_length": value}})
    if updated.matched_count == 1:
        return f"{Visuals.random_boss_attack_emoji()} Катана подросла: +{value} см!"
    await _grant_chests(container, user_id, 1, request_id)
    return f"{Visuals.random_gift_emoji()} Катаны не нашлось, Дед оставил 1 сундук в CHANCE!"


async def spawn_gift(bot, container, chat_id: int, state: dict,
                     lifetime: int = BOSSNY_GIFT_LIFETIME):
    """Публикует сообщение с кнопкой и пишет doc в bossny_gifts.

    Срок жизни страхуется дважды: best-effort задача гасит кнопку, а
    атомарный claim не даёт забрать просроченный подарок даже при
    рестарте процесса.
    """
    battle = _battle_id(state)
    gift_id = f"{battle}:{uuid.uuid4().hex[:8]}"
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    # Премиум-иконка на кнопке (паттерн banzai); обычный 🎁 остаётся
    # в тексте как фолбэк, если иконка не отрисуется.
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=GIFT_BUTTON_TEXT,
                             callback_data=CLAIM_CALLBACK_PREFIX + gift_id,
                             icon_custom_emoji_id=random.choice(GIFT_EMOJI_IDS))
    ]])
    msg = await bot.send_message(chat_id, GIFT_TEXT, parse_mode="HTML",
                                 reply_markup=keyboard)
    await container.mongo_client.database.bossny_gifts.insert_one(dict(
        _id=gift_id, battle_id=battle, chat_id=chat_id,
        message_id=msg.message_id, status="pending",
        created_at=datetime.now(timezone.utc),
        expires_at=time.time() + lifetime))
    asyncio.create_task(_expire_gift_later(bot, container, gift_id, lifetime),
                        name=f"bossny-gift-{gift_id}")
    return msg


async def _expire_gift_later(bot, container, gift_id: str, lifetime: int) -> None:
    """Гасит кнопку просроченного подарка; claim сам не даст забрать позже."""
    await asyncio.sleep(lifetime + 1)
    db = container.mongo_client.database
    doc = await db.bossny_gifts.find_one_and_update(
        {"_id": gift_id, "status": "pending"},
        {"$set": {"status": "expired", "expired_at": datetime.now(timezone.utc)}})
    if not doc:
        return
    try:
        await bot.edit_message_text(
            Visuals.premiumize(EXPIRED_TEXT), chat_id=doc["chat_id"],
            message_id=doc["message_id"], reply_markup=None, parse_mode="HTML")
    except Exception:
        logger.debug("Gift expiry edit failed gift=%s", gift_id, exc_info=True)


async def claim_gift(container, gift_id: str, user) -> tuple:
    """Атомарно забрать подарок: первый нажавший — победитель.

    Returns (status, alert_text, doc): status in claimed/taken/expired/missing.
    """
    db = container.mongo_client.database
    profile = (await container.user_service.get_or_create(
        user_id=user.id, username=user.username,
        first_name=user.first_name or ""))["user"]

    prize = roll_gift_prize()
    claimed = await db.bossny_gifts.find_one_and_update(
        {"_id": gift_id, "status": "pending", "expires_at": {"$gt": time.time()}},
        {"$set": {"status": "claimed", "claimed_by": user.id,
                  "claimed_name": user.first_name or user.username or f"User {user.id}",
                  "claimed_username": user.username or "",
                  "prize": list(prize),
                  "claimed_at": datetime.now(timezone.utc)}},
        # Mongo по умолчанию возвращает документ ДО обновления: без AFTER
        # публичное сообщение теряло ник победителя и писало «игрок».
        return_document=ReturnDocument.AFTER)
    if claimed is None:
        doc = await db.bossny_gifts.find_one({"_id": gift_id})
        if doc is None:
            return ("missing", "Этот подарок из другого боя.", None)
        if doc.get("status") == "claimed":
            who = claimer_mention_plain(doc)
            return ("taken", f"Не успел — подарок уже забрал {who}.", doc)
        # Честно помечаем истёкший подарок, чтобы кнопка не оставалась «живой».
        await db.bossny_gifts.update_one(
            {"_id": gift_id, "status": "pending"},
            {"$set": {"status": "expired", "expired_at": datetime.now(timezone.utc)}})
        return ("expired", "Подарок истёк: время вышло.", doc)

    text = await _grant_gift_prize(container, user.id, tuple(prize),
                                   f"bossny_gift:{gift_id}")
    return ("claimed", text, claimed)
