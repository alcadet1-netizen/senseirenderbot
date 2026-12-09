"""
⚔️ Обработчик битвы с боссом.
"""

import math
import asyncio
import logging
import random
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from src.bot.filters import AdminFilter
from src.core.constants import BOSSNY_BOSS_ID, BOSS_COOLDOWN_MINUTES, BOSSES, DIAMOND_EMOJI
from src.core.container import Container
from src.core.visuals import Visuals

import logging
logger = logging.getLogger(__name__)


async def safe_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        await callback.answer(text, show_alert=show_alert)
    except TelegramBadRequest as e:
        if "query is too old" in str(e):
            return
        raise e
    except (TelegramNetworkError, Exception) as e:
        if "ServerDisconnectedError" in str(e) or "Connection" in str(e):
            return
        raise e

async def delete_message_delayed(message: Message, delay: int):
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception:
        pass

router = Router(name="boss_commands")

BOSS_ZERO_DAMAGE_PHRASES = (
    "Ты промазал, но воздух ранен!",
    "Катана рассекла пустоту — сквозняк в нокауте!",
    "Красивый замах! Жаль, босс стоял в другом месте.",
    "Комар рядом с боссом поседел, а босс даже не моргнул.",
    "Пыль на арене в панике, у босса ни царапины!",
    "Тень босса просит пощады, оригинал не пострадал.",
    "Мощнейший удар по воздуху — атмосфера треснула!",
    "Сенсей делает вид, что это был тактический финт.",
    "Эпичный свист клинка! Зрители аплодируют, босс зевает.",
    "Удар ушёл в молоко — зато стойка просто загляденье!",
    "Муха на плече босса увернулась вместе с ним.",
    "Ты так грозно промахнулся, что ветер ушёл в глухую оборону!",
)

BOSS_UNLUCKY_PAYOUT_PHRASES = (
    "Тебе не повезло — в сундуке с бонусом гуляет только ветер!",
    "Тебе не повезло: монетка блеснула и укатилась в закат.",
    "Увы, тебе не повезло — казна додзё показала дно!",
    "Тебе не повезло: духи удачи развели руками, бонуса нет.",
    "Почти джекпот, но тебе не повезло — мешок Сенсея пуст!",
    "Тебе не повезло: бонусный GRAM подмигнул и испарился в тумане.",
    "Эх, тебе не повезло — сокровищница закрылась прямо перед носом!",
    "Сенсей заглянул в пул наград и вздохнул: сегодня тебе не повезло!",
    "Фортуна улыбнулась и передумала — тебе не повезло, без бонуса!",
    "Тебе не повезло: голубь с наградой улетел не туда.",
)


def get_boss_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚔️ Атака", callback_data="hit_boss")]
    ])

from src.bot.presenters.boss_presenter import BossPresenter
render_boss_caption = BossPresenter.render_boss_caption

def _is_animation_media(image_path: str) -> bool:
    """GIF/MP4 отправляются как анимация, остальное — фото."""
    return image_path.lower().endswith((".gif", ".mp4"))


async def _send_boss_animation(bot, chat_id, boss_id, image_path, caption, keyboard, container):
    """Отправляет GIF-карточку босса; кэширует file_id, чтобы не заливать
    тяжёлую анимацию заново при каждом запуске (важно на free Render)."""
    cache = container.mongo_client.database.boss_media
    kwargs = dict(chat_id=chat_id, caption=caption, parse_mode="HTML",
                  reply_markup=keyboard)
    cached = None
    try:
        cached = await cache.find_one({"_id": boss_id})
    except Exception:
        pass
    if cached and cached.get("file_id"):
        try:
            return await bot.send_animation(animation=cached["file_id"], **kwargs)
        except Exception:
            logger.warning("Cached boss animation file_id rejected; re-uploading")
    msg = await bot.send_animation(animation=FSInputFile(image_path), **kwargs)
    file_id = getattr(getattr(msg, "animation", None), "file_id", None)
    if file_id:
        try:
            await cache.update_one({"_id": boss_id},
                                   {"$set": {"file_id": file_id}}, upsert=True)
        except Exception:
            logger.warning("Could not cache boss animation file_id")
    return msg


async def launch_boss(
    bot, chat_id, boss_id, container, duration=None, reward_settings=None
):
    target = getattr(bot, 'game_chat_id', None)
    if target is not None and chat_id != target:
        raise ValueError('Босс доступен только в @airchatton.')
    boss_service = container.boss_service

    from src.services.boss_settlement_service import settle_boss
    async with boss_service._lock:
        current = await boss_service.get_state()
        if target is not None and current and current.get('chat_id') and current['chat_id'] != target:
            raise ValueError('Старая игра в другом чате требует проверки администратора.')
        if current and (current.get('settlement_kind') or
                (current.get('deadline') and current['deadline'] <= time.time())):
            await settle_boss(container.mongo_client)
        state = await boss_service.start_boss(
            boss_id, duration_hours=duration, reward_settings=reward_settings
        )

    # Image
    image_path = await boss_service.get_boss_image(boss_id)
    caption = render_boss_caption(state)

    msg = None
    if image_path and _is_animation_media(image_path):
        msg = await _send_boss_animation(
            bot, chat_id, boss_id, image_path, caption,
            get_boss_keyboard(), container
        )
    elif image_path:
        msg = await bot.send_photo(
            chat_id=chat_id,
            photo=FSInputFile(image_path),
            caption=caption,
            parse_mode="HTML",
            reply_markup=get_boss_keyboard()
        )
    else:
        msg = await bot.send_message(
            chat_id=chat_id,
            text=caption,
            parse_mode="HTML",
            reply_markup=get_boss_keyboard()
        )

    if msg:
        await boss_service.set_message_data(chat_id, msg.message_id, has_photo=bool(image_path))
        # Pin the boss message
        try:
            await bot.pin_chat_message(chat_id=chat_id, message_id=msg.message_id, disable_notification=True)
        except Exception as e:
            # If pinning fails (e.g., no rights), log but don't stop the boss launch
            logger.warning(f"Failed to pin boss message in chat {chat_id}: {e}")

from aiogram.fsm.context import FSMContext
from src.bot.handlers.boss_editor import BossEditorFSM

def random_boss_for_battle() -> str:
    """Сезонные боссы вызываются только своей командой, не случайным пулом."""
    return random.choice([boss_id for boss_id, cfg in BOSSES.items()
                          if not cfg.get("seasonal")])


@router.message(Command("senseibossny"))
async def sensei_boss_ny(message: Message, command: CommandObject, container: Container):
    """🎄 Новогодний босс «Дед Хэшблейд»: механики /senseiboss + дары и куранты."""
    if message.chat.type in {'group', 'supergroup'}:
        member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
        if member.status not in {'administrator', 'creator'}:
            await message.answer('⛔ Запускать босса может администратор чата.')
            return
    elif not await AdminFilter()(message):
        return
    try:
        hours = float(command.args or '1')
        if not math.isfinite(hours) or not 0 < hours <= 24:
            raise ValueError
    except ValueError:
        await message.answer('🎄 /senseibossny 1 — Дед Хэшблейд на 1 час. Допустимо: больше 0, до 24 часов.')
        return
    try:
        await launch_boss(message.bot, message.chat.id, BOSSNY_BOSS_ID, container, duration=hours)
    except ValueError as exc:
        await message.answer(str(exc))


@router.message(Command("senseiboss"))
async def sensei_boss(message: Message, command: CommandObject, container: Container, state: FSMContext):
    boss_service = container.boss_service
    if message.chat.type in {'group', 'supergroup'}:
        member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
        if member.status not in {'administrator', 'creator'}:
            await message.answer('⛔ Запускать босса может администратор чата.')
            return
        try:
            hours = float(command.args or '1')
            if not math.isfinite(hours) or not 0 < hours <= 24:
                raise ValueError
        except ValueError:
            await message.answer('⚔️ /senseiboss 1 — случайный босс на 1 час. Допустимо: больше 0, до 24 часов.')
            return
        try:
            await launch_boss(message.bot, message.chat.id, random_boss_for_battle(), container, duration=hours)
        except ValueError as exc:
            await message.answer(str(exc))
        return
    if not await AdminFilter()(message):
        return

    # Check if boss exists
    current_state = await boss_service.get_state()
    if current_state and not current_state.get("is_dead") and not current_state.get("is_expired") and current_state.get("hp", 0) > 0:
        await message.answer(f"{Visuals.random_warning_emoji()} Бой уже идет!", parse_mode="HTML")
        return

    if message.chat.type != "private":
        await message.answer(f"{Visuals.random_warning_emoji()} Настройка босса доступна только в ЛС.", parse_mode="HTML")
        return

    await state.set_state(BossEditorFSM.choosing_action)
    # Import and show the actual boss editor
    from src.bot.handlers.boss_editor import show_editor
    await show_editor(message, container, state)


@router.message(Command("killboss"), AdminFilter())
async def kill_boss(message: Message, container: Container):
    """Принудительно убить босса (без наград)."""
    boss_service = container.boss_service

    state = await boss_service.get_state()
    if not state or state.get("is_dead") or state.get("is_expired"):
        await message.answer(f"{Visuals.random_warning_emoji()} Активного босса нет.", parse_mode="HTML")
        return

    await boss_service.stop_boss()
    from src.services.boss_runtime import refresh_boss
    await refresh_boss(message.bot, container, force=True)
    await message.answer(
        "💀 <b>Босс был убит Сенсеем с одного удара.</b>\n❌ Битва остановлена, награды не выданы.",
        parse_mode="HTML"
    )



@router.message(F.text.lower().in_({"файт", "fight", "атака", "attack", "бить", "hit"}))
async def cmd_fight(message: Message, container: Container):
    state = await container.boss_service.get_state()
    if (not state or state.get('chat_id') != message.chat.id or state.get("is_dead")
            or state.get("is_expired") or state.get("hp", 0) <= 0):
        return
    try:
        await message.delete()
    except Exception:
        pass
    await process_boss_attack(message, container, is_ult=False)

@router.message(Command("ulta"))
@router.message(F.text.lower().in_({"ульта", "ult", "ultra", "ultimate", "/ulta"}))
async def cmd_ult(message: Message, container: Container):
    state = await container.boss_service.get_state()
    if (not state or state.get('chat_id') != message.chat.id or state.get("is_dead")
            or state.get("is_expired") or state.get("hp", 0) <= 0):
        return
    try:
        await message.delete()
    except Exception:
        pass
    await process_boss_attack(message, container, is_ult=True)

async def process_boss_attack(event: CallbackQuery | Message, container: Container, is_ult: bool):
    """
    Unified handler for boss attacks (Hit & Ult).
    Supports both CallbackQuery (buttons) and Message (text commands).
    """
    boss_service = container.boss_service
    user = event.from_user
    if user is None:
        return
    user_id = user.id
    is_callback = isinstance(event, CallbackQuery)

    battle = await boss_service.get_state()
    origin = event.message if is_callback else event
    if origin is None or not battle or battle.get('chat_id') != origin.chat.id:
        if is_callback:
            await safe_answer(event, 'Этот бой недоступен в этом чате.', show_alert=True)
        return
    if is_callback and battle.get('message_id') != origin.message_id:
        await safe_answer(event, 'Это кнопка предыдущего боя.', show_alert=True)
        return

    # Get user data for katana
    user_data = await container.user_service.get_or_create(
        user_id=user_id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        is_bot=user.is_bot or False,
    )
    user_db = user_data["user"]

    if not user_db.get("has_katana", False):
        msg = "🚫 У тебя нет катаны! (Нужен предмет 'katana')"
        if is_callback:
            return await safe_answer(event, msg, show_alert=True)
        else:
            # Silent fail for text commands if no boss, but here we don't know if boss exists yet.
            # But usually we shouldn't spam.
            return

    katana_length = user_db.get("katana_length", 0.0)

    # Check minimum level requirement (from source bot)
    player_level = container.level_service.get_level(user_db.get("xp", 0))
    min_level = 5
    if player_level < min_level:
        msg = f"🚫 Минимальный уровень для участия в битве с боссом — {min_level}."
        if is_callback:
            return await safe_answer(event, msg, show_alert=True)
        else:
            sent = await event.answer(msg)
            asyncio.create_task(delete_message_delayed(sent, 3))
            return

    # Calculate BASE damage
    base_damage = random.randint(10, 20)
    crit_bonus = int(katana_length * 0.5)
    damage = base_damage + crit_bonus

    try:
        # result returns: BossAttackResult object
        result_obj = await boss_service.attack_boss(user_id, user.first_name, damage, is_ult=is_ult,
            expected_battle=battle.get('battle_id', battle.get('start_time')), expected_chat=origin.chat.id)

        state = result_obj.state
        result = result_obj.result_type
        actual_dmg = result_obj.actual_damage

    except ValueError as e:
        # Cooldown or requirements
        err_msg = str(e)

        # Check for Ult Cooldown to apply special notification
        if "Ульта на перезарядке" in err_msg:
            # "Уведомление ульта на перезарядке появляется с именем того ктовызывал на 5 секунд и исчезает"
            msg_text = f"⚠️ {user.first_name}, {err_msg}"

            sent_msg = None
            if is_callback:
                await safe_answer(event) # Close loading state
                sent_msg = await event.message.answer(msg_text)
            else:
                sent_msg = await event.answer(msg_text)

            if sent_msg:
                asyncio.create_task(delete_message_delayed(sent_msg, 5))
            return

        msg = f"⚠️ {err_msg}"
        if is_callback:
            return await safe_answer(event, msg, show_alert=True)
        else:
            sent = await event.answer(msg)
            asyncio.create_task(delete_message_delayed(sent, 3))
            return

    if not state:
        msg = "❌ Босс уже мёртв!"
        if is_callback:
            return await safe_answer(event, msg, show_alert=True)
        else:
            return # Silent if no boss

    # The origin chat was already validated against this battle. A missing
    # card ID must not suppress rewards after the damage has been applied.
    chat_id = origin.chat.id

    if result == "expired":
        from src.services.boss_runtime import refresh_boss
        await refresh_boss(event.bot, container, force=True)
        if is_callback:
            await safe_answer(event, 'Время вышло — босс сбежал.', show_alert=True)
        return

    if result == "dead":
        msg = "❌ Босс уже мёртв!"
        if is_callback:
            await safe_answer(event, msg, show_alert=True)
        return

    if result == "evaded":
        actual_dmg = 0

    # Result is "hit", "killed", or 0-damage miss ("evaded").
    # Only confirmed transfers are announced as payouts; unconfirmed transfers or
    # exhausted pools show a humorous "unlucky" line while remaining recorded for
    # reconciliation by the reward service.
    user_display = Visuals.escape(user.username or user.full_name or f"User {user_id}")
    if user.username:
        user_mention = f"@{user.username}"
    else:
        user_mention = f'<a href="tg://user?id={user_id}">{user_display}</a>'

    if is_ult:
        alert_text = f"⚡ Ульта · {user_mention} · <b>−{actual_dmg} HP</b>"
    else:
        alert_text = f"{Visuals.random_boss_attack_emoji()} {user_mention} · <b>−{actual_dmg} HP</b>"

    if actual_dmg <= 0:
        alert_text += f"\n💨 {random.choice(BOSS_ZERO_DAMAGE_PHRASES)}"

    if not is_ult and actual_dmg >= 20 and player_level >= 5:
        try:
            reward_settings = await boss_service.get_reward_settings()
            logger.info("[BOSS GRAM] user=%s dmg=%s level=%s settings=%s",
                        user_id, actual_dmg, player_level, reward_settings)
            if random.random() < reward_settings["drop_chance"]:
                reward_amount = round(random.uniform(reward_settings["reward_min"], reward_settings["reward_max"]), 4)
                from src.services.boss_reward_service import award_boss_gram
                event_key = f"cb:{event.id}" if is_callback else f"msg:{origin.chat.id}:{origin.message_id}"
                payout = await award_boss_gram(container, state, user_id, reward_amount, event_key)
                if payout == 'confirmed':
                    alert_text += f"\n{DIAMOND_EMOJI} <b>LUCKY HIT!</b> +{reward_amount} GRAM — xRocket подтвердил перевод."
                elif payout in ('pool_exhausted', 'rejected', 'needs_review'):
                    alert_text += f"\n🎲 {random.choice(BOSS_UNLUCKY_PAYOUT_PHRASES)}"
                    if payout in ('rejected', 'needs_review'):
                        logger.warning("Boss GRAM receipt requires reconciliation: user=%s status=%s", user_id, payout)
        except Exception:
            # The hit was already applied. Never retry an ambiguous payout or
            # suppress its damage message because a reward lookup/transfer failed.
            logger.exception('Boss GRAM receipt requires reconciliation')

    # 🎄 Сезонные дары: случайные сундуки/Coin-бонус за удар и подарок
    # автора 12-го удара («Бой курантов»). Никогда не ломают боевой поток.
    if state.get("seasonal") and result in ("hit", "killed") and actual_dmg > 0:
        hit_count = int((state.get("hits", {}).get(str(user_id)) or {}).get("count", 0))
        try:
            from src.services.bossny_service import apply_hit_extras, grant_midnight_gift
            if result_obj.event == "ny_midnight":
                ny_lines = await grant_midnight_gift(container, state, user_id, hit_count)
            else:
                ny_lines = await apply_hit_extras(container, state, user_id, hit_count)
            if ny_lines:
                alert_text += "\n" + "\n".join(ny_lines)
        except Exception:
            logger.exception("bossny extras failed; hit and card unaffected")

    # 🎄 Случайный «подарок под ёлкой»: сообщение с кнопкой на 30 секунд.
    # Решение о спавне принято в locked-бое (gift_due), здесь — публикация.
    if getattr(result_obj, "gift_due", False):
        try:
            from src.services.bossny_service import spawn_gift
            await spawn_gift(event.bot, container, chat_id, state)
        except Exception:
            # Бой и награды важнее подарка: спавн best-effort.
            logger.exception("bossny gift spawn failed")

    # Send hit result + GRAM reward announcement as ONE message in the chat
    # (kept in chat — not auto-deleted, so players can see the outcome)
    callback_answered = False
    if alert_text:
        try:
            await event.bot.send_message(chat_id, alert_text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"[BOSS GRAM] user={user_id} failed to send chat message: {e}")
            if is_callback:
                plain_alert = re.sub(r"<[^>]+>", "", alert_text)[:200]
                await safe_answer(event, plain_alert, show_alert=True)
                callback_answered = True

    # Acknowledge callback to remove loading state on button
    if is_callback and not callback_answered:
        await safe_answer(event)

    # One authoritative card; no duplicate phase/victory announcements.
    from src.services.boss_runtime import refresh_boss
    await refresh_boss(event.bot, container, force=result == 'killed')

@router.callback_query(F.data == "hit_boss")
async def hit_boss(callback: CallbackQuery, container: Container):
    await process_boss_attack(callback, container, is_ult=False)


@router.callback_query(F.data == "ult_boss")
async def ult_boss(callback: CallbackQuery):
    # Retire buttons already published by an earlier build; do not execute ult.
    await safe_answer(callback, "Ульта вызывается сообщением «ульта» или /ulta.", show_alert=True)


@router.callback_query(F.data.startswith("bossny_gift:"))
async def claim_bossny_gift(callback: CallbackQuery, container: Container):
    """Первый нажавший забирает подарок; остальным — честный отказ."""
    if callback.from_user is None or callback.from_user.is_bot:
        await safe_answer(callback)
        return
    gift_id = (callback.data or "")[len("bossny_gift:"):]
    if not gift_id:
        await safe_answer(callback)
        return
    from src.services.bossny_service import claim_gift
    try:
        status, alert, doc = await claim_gift(container, gift_id, callback.from_user)
    except Exception:
        logger.exception("bossny gift claim failed gift=%s", gift_id)
        await safe_answer(callback, "Подарок недоступен, попробуй позже.", show_alert=True)
        return
    await safe_answer(callback, alert, show_alert=True)
    if status == "claimed" and doc:
        from src.core.visuals import Visuals
        from src.services.bossny_service import CLAIMED_TEXT, claimer_mention_html
        try:
            await callback.bot.edit_message_text(
                CLAIMED_TEXT.format(emoji=Visuals.random_gift_emoji(),
                                    mention=claimer_mention_html(doc)),
                chat_id=doc["chat_id"], message_id=doc["message_id"],
                reply_markup=None, parse_mode="HTML")
        except Exception:
            logger.debug("Gift claim edit failed gift=%s", gift_id, exc_info=True)
