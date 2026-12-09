"""🎄 Сезонные дары «Деда Хэшблейда» (/senseibossny).

Всё, что начисляет деньги/сундуки, — идемпотентно и транзакционно:
ключи строятся из battle_id + user_id + счётчика удара, поэтому повторная
обработка того же удара не задублирует выдачу. Основные выплаты боя
(фонд победы/штраф) остаются в boss_settlement_service.
"""
import logging
import random
from datetime import datetime, timezone

from src.core.constants import (
    BOSSNY_CHEST_CHANCE,
    BOSSNY_CHEST_MAX,
    BOSSNY_COIN_CHANCE,
    BOSSNY_COIN_MAX,
    BOSSNY_COIN_MIN,
    BOSSNY_FREEZE_SECONDS,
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
            lines.append(f"🎁 {random.choice(GIFT_PHRASES)} "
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
              f"❄️ Дед Хэшблейд скован праздничным волшебством: урон ×2 на {freeze} с!")
    request_id = f"bossny:{battle}:{user_id}:{hit_count}:midnight"
    try:
        await _grant_chests(container, user_id, BOSSNY_MIDNIGHT_CHESTS, request_id)
        return [f"{header}\n🎅 Подарок автору 12-го удара: "
                f"+{BOSSNY_MIDNIGHT_CHESTS} {chest_word(BOSSNY_MIDNIGHT_CHESTS)} в CHANCE!"]
    except GameError as exc:
        logger.warning("bossny midnight gift skipped user=%s: %s", user_id, exc)
        return [header]
