"""
👤 Обработчики пользовательских команд.
"""

import os
import asyncio
import random
import re
import logging
import html
from aiogram import Router, F
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.types import Message, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from aiogram.exceptions import TelegramBadRequest

from src.bot.filters import AdminFilter, PrivateChatFilter
from src.core.config import settings
from src.core.container import Container
from src.core.visuals import Visuals
from aiogram.utils.deep_linking import create_start_link
from src.bot.handlers.dojo import cmd_dojo, dojo_url
from src.bot.presenters.hedgehog_presenter import launch_hedgehog
from src.bot.presenters.katana_presenter import send_katana_upgrade, send_current_katana
from src.texts.donate_prompts import katana_insufficient_text
from src.core.exceptions import (
    DailyAlreadyClaimedError,
    InsufficientFundsError,
    InsufficientTicketsError,
    UserNotFoundError,
    CooldownError,
    NoKatanaError,
)
from src.bot.keyboards import (
    get_profile_keyboard,
    get_exchange_keyboard,
    get_top_keyboard,
    get_crypto_start_keyboard,
    get_main_keyboard,
)
from src.bot.keyboards.inline import MenuCb, get_start_keyboard, get_katana_top_keyboard
import math

logger = logging.getLogger(__name__)

router = Router(name="user_commands")


def get_mention(user) -> str:
    """Safe mention construction."""
    if user.username:
        return f"@{user.username}"
    return f"<b>{html.escape(user.full_name)}</b>"


async def _katana_snapshot(container: Container, user_id: int, fallback_length: float):
    """Current length and live rank, bounded so a slow leaderboard cannot stall a card."""
    length = float(fallback_length or 0)
    try:
        position = await asyncio.wait_for(
            container.user_service.get_katana_position(user_id), timeout=2)
    except Exception:
        logger.warning("Katana leaderboard lookup unavailable")
        position = None
    if position is not None:
        length = float(position['length'])
    return length, position


async def show_profile(
    message: Message,
    container: Container,
    user,
    is_edit: bool = False,
    with_katana: bool = True,
):
    """Отобразить профиль."""
    mention = get_mention(user)

    profile = await container.user_service.get_profile(user.id)

    if not profile:
        # Пытаемся создать, если нет
        await container.user_service.get_or_create(
            user_id=user.id,
            username=user.username,
            first_name=user.first_name or "",
            last_name=user.last_name,
            is_bot=user.is_bot or False,
        )
        profile = await container.user_service.get_profile(user.id)

        if not profile:
            text = f"{mention}\n\n❌ Профиль не найден. Попробуйте /start"
            try:
                if is_edit:
                    await message.edit_text(text, parse_mode="HTML")
                else:
                    await message.answer(text, parse_mode="HTML")
            except Exception as e:
                logger.error(f"❌ Failed to send profile not found message: {e}")
            return

    katana_length = profile.get("katana_length", 0.0)
    position = None
    if with_katana and profile.get("has_katana"):
        # Resolve the live length before painting so the card and the GIF
        # cannot disagree when an upgrade lands between two reads.
        katana_length, position = await _katana_snapshot(
            container, user.id, katana_length)

    card = Visuals.profile_card(
        username=user.full_name,
        level=profile["level"],
        level_name=profile["level_name"],
        xp=profile["xp"],
        xp_next=profile["xp_next"],
        coins=profile["coins"],
        tickets=profile["tickets"],
        messages=profile["messages"],
        streak=profile["streak"],
        has_katana=profile["has_katana"],
        katana_length=katana_length,
        achievements_count=profile["achievements_count"],
        wins=profile.get("wins", 0),
        losses=profile.get("losses", 0),
        role=profile.get("role"),
    )

    miner_url = dojo_url(container.settings)
    private = message.chat.type == "private"
    markup = get_profile_keyboard(
        user_id=user.id, has_katana=profile["has_katana"], dojo_url=miner_url if private else None,
        miner_link=await create_start_link(message.bot, "dojo") if miner_url and not private else None,
    )

    text = card
    if position:
        text += f"\n🏆 /topkatana: №{position['rank']} из {position['total']}"

    try:
        if is_edit:
            await message.edit_text(text, parse_mode="HTML", reply_markup=markup)
        else:
            await message.answer(text, parse_mode="HTML", reply_markup=markup)
        logger.info(f"✅ Profile shown for {user.id}")
    except Exception as e:
        logger.error(f"❌ Failed to send profile card: {e}")
        return


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, container: Container) -> None:
    """Команда /start."""
    logger.info(f"👉 [CMD] cmd_start triggered by {message.from_user.id}")
    if not message.from_user:
        return

    # Новый игрок в личке сначала проходит капчу. Проверка стоит до создания
    # профиля: пока человек не доказал, что он человек, профиль и стартовый
    # набор ему не положены.
    if message.chat.type == "private":
        service = getattr(container, "captcha_service", None)
        if service is not None:
            try:
                passed = await service.is_passed(message.from_user.id)
            except Exception:
                passed = True  # база недоступна — не запираем игрока
            if not passed:
                from src.bot.presenters.captcha_presenter import CaptchaPresenter

                # Диплинк сохраняем ДО выдачи капчи: issue() перезаписывает
                # документ состояния, и записанное после неё поле выжило бы
                # только случайно.
                if command.args:
                    await service.save_pending_start_args(message.from_user.id, command.args)

                # keep_active: если игрок уже получил капчу, показываем ту же
                # реакцию. Иначе повторный /start менял ожидание и обнулял
                # кнопку на предыдущем сообщении.
                state = await service.issue(message.from_user.id, keep_active=True)
                sent = await message.answer(
                    CaptchaPresenter.render_request(
                        state["reaction"], message.from_user.first_name or "друг"
                    ),
                    parse_mode="HTML",
                    reply_markup=CaptchaPresenter.keyboard(state["reaction"], state["nonce"]),
                )
                await service.attach_message(message.from_user.id, sent.message_id)
                return

    registration = await container.user_service.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name or "",
        last_name=message.from_user.last_name,
    )

    if registration.get("created"):
        try:
            name = message.from_user.username or message.from_user.first_name or f"User {message.from_user.id}"
            await message.answer(
                Visuals.welcome_bonus_message(name, coins=registration["user"]["coins"]),
                parse_mode="HTML",
            )
        except Exception:
            logger.exception("Failed to send starter kit notice for user %s", message.from_user.id)

    if command.args == 'dojo':
        await cmd_dojo(message, container)
        return

    if command.args == 'referrals_menu':
        from src.bot.handlers.referral import cmd_ref
        await cmd_ref(message, container)
        return

    if command.args and command.args.startswith("pet_"):
        from src.bot.presenters.daily_hedgehog import open_pet
        await open_pet(message, message.from_user, container, command.args[4:])
        return

    if command.args and command.args.startswith("hedgehog_"):
        await launch_hedgehog(message, message.from_user, container, token=command.args[len("hedgehog_"):])
        return

    # Обработка реферальной ссылки
    args = command.args
    if args and args.startswith("ref_"):
        # Используем ReferralService
        _, msg = await container.referral_service.process_referral(message.from_user.id, args)
        try:
            await message.answer(msg, parse_mode="HTML")
        except Exception as e:
            logger.error(f"❌ Failed to send referral message: {e}")

    # Обработка ссылки на активацию чека
    elif args and args.startswith("check_"):
        try:
            # Формат: check_{check_code}_{referrer_id}
            # check_code имеет формат sc_<16 hex chars> например: sc_8a4f7161657fec2d
            parts = args.split("_")
            if len(parts) >= 4 and parts[0] == "check" and parts[1] == "sc":
                # check_code = sc_<16 hex chars> = parts[1] + "_" + parts[2]
                check_code = f"{parts[1]}_{parts[2]}"
                referrer_id = int(parts[3])

                # Сохраняем referrer_id в Redis для текущего пользователя
                # Это понадобится при активации чека через callback
                await container.redis.set(
                    f"user:{message.from_user.id}:check_referrer",
                    str(referrer_id),
                    ex=3600  # Истекает через 1 час
                )
                logger.info(f"🔗 Set check referrer for user {message.from_user.id}: {referrer_id} for check {check_code}")
            else:
                logger.warning(f"Unexpected check link format: {args}")
        except (ValueError, IndexError) as e:
            logger.warning(f"Failed to parse check activation link args '{args}': {e}")

    mention = get_mention(message.from_user)

    # 1. Основное меню (Reply)
    reply_markup = get_main_keyboard() if message.chat.type == "private" else None
    try:
        await message.answer(
            "👋",
            reply_markup=reply_markup
        )
    except Exception as e:
        logger.error(f"❌ Failed to send handshake: {e}")

    # 2. Интерактивное меню (Inline)
    text = Visuals.start_menu(message.from_user.first_name)

    if message.chat.type == "private":
        text += "\n\nПроект существует в том числе на ваши пожертвования, если вам нравится бот можете поддержать автора <code>https://t.me/xrocket?start=inv_uBCMaE7YvzGJYwF</code>"

    try:
        await message.answer(
            f"{mention}\n\n{text}",
            parse_mode="HTML",
            reply_markup=get_start_keyboard(
                message.from_user.id,
                dojo_url=dojo_url(container.settings)
                if message.chat.type == "private" else None,
            )
        )
        logger.info(f"✅ Start menu sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Failed to send start menu: {e}")


@router.message(Command("upkatana"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/upkatana(@\w+)?\b"))
@router.message(F.text.lower().in_({"ап катана", "\\upkatana"}))
async def cmd_upkatana(message: Message, container: Container):
    """Команда /upkatana - улучшение катаны."""
    if not message.from_user:
        return
    logger.info(f"👉 [CMD] cmd_upkatana triggered by {message.from_user.id}")

    mention = get_mention(message.from_user)

    try:
        result = await container.economy_service.upgrade_katana(message.from_user.id)
        # The upgrade returns the bank share immediately; drop the 60 s
        # /senseibank and Mini App bank cache so the receipt matches the bank.
        stats = getattr(container, "stats_service", None)
        if stats is not None:
            stats.invalidate()

        if container.settings.widgets_enabled:
            await send_katana_upgrade(
                message, message.from_user.id,
                message.from_user.username or message.from_user.full_name,
                result, animate=container.settings.widget_animations_enabled,
                container=container,
            )
            logger.info("Katana upgrade receipt sent for user %s", message.from_user.id)
            return

        # Успех или неудача (но транзакция прошла)
        is_upgraded = result["is_upgraded"]
        growth = result["growth"]
        new_length = result["new_length"]
        cost = result["cost"]

        text = Visuals.katana_upgrade_result(
            is_success=is_upgraded,
            growth=growth,
            length=new_length,
            cost=cost
        )

        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")
        logger.info(f"✅ Upkatana result sent to {message.from_user.id}")

    except UserNotFoundError:
        await message.answer(f"{mention}\n\n❌ Профиль не найдено!")

    except NoKatanaError:
        await message.answer(f"{mention}\n\n❌ У тебя нет катаны! Купи её в /mysensei.")

    except CooldownError as e:
        await message.answer(
            f"{mention}\n\n"
            f"⏳ <b>Мастер устал...</b>\n"
            f"{e}\nПоследний результат: /katanaresult",
            parse_mode="HTML"
        )

    except InsufficientFundsError as e:
        await message.answer(
            f"{mention}\n\n"
            f"{katana_insufficient_text(e.required, e.available)}",
            parse_mode="HTML"
        )

    except Exception as e:
        logger.error(f"❌ Error in cmd_upkatana: {e}", exc_info=True)
        await message.answer("Не удалось показать итог. Проверь последнюю сохранённую попытку: /katanaresult. Повторять улучшение не нужно.", parse_mode=None)


@router.message(Command("katanaresult"))
async def cmd_katana_result(message: Message, container: Container):
    if not message.from_user:
        return
    profile = await container.mongo_client.database.users.find_one(
        {'id': message.from_user.id}, {'last_katana_receipt': 1, 'last_katana_up': 1}) or {}
    receipt = profile.get('last_katana_receipt')
    if not receipt:
        await message.answer('Сохранённого результата пока нет. Текущая катана: /mykatana.', parse_mode=None)
        return
    outcome = 'Улучшение удалось' if receipt['is_upgraded'] else 'Попытка неудачна'
    await message.answer(f"Последняя заточка · {profile['last_katana_up']:%d.%m.%Y %H:%M} UTC\n"
                         f"{outcome}: {receipt['old_length']:.2f} → {receipt['new_length']:.2f} см\n"
                         f"Стоимость попытки: {receipt['cost']:g} Coin", parse_mode=None)


@router.message(Command("mykatana"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/mykatana(@\w+)?\b"))
@router.message(F.text.lower().in_({"моя катана"}))
async def cmd_mykatana(message: Message, container: Container) -> None:
    """Команда /mykatana - информация о катане."""
    if not message.from_user:
        return
    logger.info(f"👉 [CMD] cmd_mykatana triggered by {message.from_user.id}")

    mention = get_mention(message.from_user)

    try:
        profile = await container.user_service.get_profile(message.from_user.id)
        if not profile or not profile.get("has_katana"):
            await message.answer(f"{mention}\n\n❌ У тебя нет катаны! Купи её в магазине.")
            return

        # Use the exact length used by the rank calculation, not an older
        # profile read if an upgrade happened between the two requests.
        length, position = await _katana_snapshot(
            container, message.from_user.id, profile.get("katana_length", 0.0))
        await send_current_katana(
            message, length, position=position,
            owner_name=message.from_user.full_name,
            animate=getattr(getattr(container, 'settings', None), 'widget_animations_enabled', True),
            container=container,
        )
        logger.info(f"✅ Mykatana info sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Error in cmd_mykatana: {e}", exc_info=True)


@router.message(Command("senseihelp", "помощь", "help"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/senseihelp(@\w+)?\b"))
@router.message(F.text.lower().in_({"сенсей помоги", "сенсей что умеешь?"}))
async def cmd_help(message: Message):
    """Команда /senseihelp."""
    logger.info(f"👉 [CMD] cmd_help triggered by {message.from_user.id}")

    # Check permissions: User can only use in chat (groups), Admin can use everywhere
    is_admin = message.from_user.id in settings.admin_ids
    is_private = message.chat.type == "private"

    if is_private and not is_admin:
        await message.answer(f"{Visuals.random_warning_emoji()} Эта команда доступна только в групповых чатах.", parse_mode="HTML")
        return

    mention = get_mention(message.from_user)

    try:
        if is_admin:
            # The administrator needs the complete, paginated command
            # catalogue, not the short player-facing card.
            from src.bot.admin_help import admin_help_pages
            for page in admin_help_pages():
                await message.answer(page, parse_mode=None)
            logger.info(f"✅ Admin help sent to {message.from_user.id}")
            return
        text = Visuals.help_card()
        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")
        logger.info(f"✅ Help sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Failed to send help: {e}", exc_info=True)


@router.message(Command("mysensei", "профиль", "profile"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/mysensei(@\w+)?\b"))
@router.message(F.text.lower() == "мой сенсей")
@router.message(F.text == "👤 Профиль", PrivateChatFilter())
async def cmd_profile(message: Message, container: Container) -> None:
    """Команда /mysensei - профиль."""
    logger.info(f"👉 [CMD] cmd_profile triggered by {message.from_user.id}")
    if not message.from_user:
        return

    # Check cooldown - disabled for now
    # TODO: Implement cooldown using MongoDB
    pass

    await show_profile(message, container, message.from_user)


@router.message(Command("mycoin", "balance"))
@router.message(F.text.lower() == "мой балик")
async def cmd_mycoin(message: Message, container: Container) -> None:
    """Команда /mycoin, /balance и 'Мой балик' — тот же баланс, что в майнере."""
    logger.info(f"👉 [CMD] cmd_mycoin triggered by {message.from_user.id}")
    if not message.from_user:
        return

    user_id = message.from_user.id
    profile = await container.user_service.get_profile(user_id)

    if not profile:
        await message.answer("❌ Профиль не найден. Напиши /start", parse_mode="HTML")
        return

    coins = profile["coins"]
    usdt_value = coins * 0.0002

    mention = get_mention(message.from_user)

    text = (
        f"{mention}\n\n"
        f"💰 <b>Твой баланс:</b> {Visuals._fmt_coins(coins)} COIN\n"
        f"💱 <b>Оценка:</b> ≈ {usdt_value:,.2f} USDT\n"
        f"⛏ Это тот же баланс, что в майнере /dojo."
    ).replace(",", " ")

    markup = None
    miner_url = dojo_url(container.settings) if message.chat.type == "private" else None
    if miner_url:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="⛏ Открыть майнер", web_app=WebAppInfo(url=miner_url)),
        ]])
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.message(Command("senseitop", "топ", "top", "рейтинг"))
async def cmd_top(message: Message, container: Container):
    """Команда /senseitop - топы."""
    logger.info(f"👉 [CMD] cmd_top triggered by {message.from_user.id}")
    mention = get_mention(message.from_user)

    try:
        top_xp = await container.user_service.get_top_by_xp(10)

        text = Visuals.top_table(
            title="ТОП ПО XP",
            emoji="⚡",
            items=top_xp,
            value_key="xp"
        )

        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML", reply_markup=get_top_keyboard(user_id=message.from_user.id))
        logger.info(f"✅ Top sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Error in cmd_top: {e}", exc_info=True)


@router.message(Command("topkatana"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/topkatana(@\w+)?\b"))
async def cmd_topkatana(message: Message, container: Container):
    """Команда /topkatana - топ катан с артами."""
    logger.info(f"👉 [CMD] cmd_topkatana triggered by {message.from_user.id}")
    mention = get_mention(message.from_user)

    try:
        # Получаем топ 10 для первой страницы
        limit = 10
        offset = 0

        result = await container.user_service.get_top_by_katana(limit, offset)
        items = result["items"]
        total = result["total"]

        total_pages = math.ceil(total / limit)

        text = Visuals.top_katana_table(
            title="ТОП КАТАН",
            emoji="🗡️",
            items=items,
            offset=offset
        )

        # Показываем клавиатуру пагинации только если есть что листать
        if total_pages > 1:
            reply_markup = get_katana_top_keyboard(user_id=message.from_user.id, page=1, total_pages=total_pages)
        else:
            reply_markup = None

        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML", reply_markup=reply_markup)
        logger.info(f"✅ Top katana sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Error in cmd_topkatana: {e}", exc_info=True)


@router.message(Command("senseidaily", "бонус", "daily"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/senseidaily(@\w+)?\b"))
@router.message(F.text.lower().in_({"ежа", "фарм", "фармить", "фарма", "ферма"}))
@router.message(F.text == "🎁 Бонус", PrivateChatFilter())
async def cmd_daily(message: Message, container: Container):
    """Обычный ежедневный приз с фото в чате."""
    if message.from_user:
        await launch_hedgehog(message, message.from_user, container)


@router.message(Command("senseiobmen", "обмен", "exchange"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/senseiobmen(@\w+)?\b"))
async def cmd_exchange(message: Message):
    """Команда /senseiobmen - обмен."""
    logger.info(f"👉 [CMD] cmd_exchange triggered by {message.from_user.id}")
    mention = get_mention(message.from_user)

    try:
        text = Visuals.exchange_info_card()

        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML", reply_markup=get_exchange_keyboard(user_id=message.from_user.id))
        logger.info(f"✅ Exchange sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Error in cmd_exchange: {e}", exc_info=True)


@router.message(Command("senseibank"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/senseibank(@\w+)?\b"))
async def cmd_senseibank(message: Message, container: Container):
    """Команда /senseibank - статистика банка."""
    logger.info(f"👉 [CMD] cmd_senseibank triggered by {message.from_user.id}")
    if not message.from_user:
        return

    mention = get_mention(message.from_user)

    try:
        stats = await container.stats_service.get_admin_stats()

        text = Visuals.bank_card(stats)
        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")
        logger.info(f"✅ Bank stats sent to {message.from_user.id}")
    except Exception as e:
        logger.error(f"❌ Error in cmd_senseibank: {e}", exc_info=True)


@router.message(Command("senseiuser"))
@router.message(F.text.regexp(r"(?i)(?:^|\s)/senseiuser(@\w+)?\b"))
async def cmd_senseiuser(message: Message, container: Container):
    """Команда /senseiuser - количество пользователей."""
    logger.info(f"👉 [CMD] cmd_senseiuser triggered by {message.from_user.id}")
    if not message.from_user:
        return

    mention = get_mention(message.from_user)

    try:
        stats = await container.stats_service.get_admin_stats()
        total_users = stats.get("users", {}).get("total", 0)

        width = 24
        lines = [
            Visuals.frame_top_left(width),
            Visuals.frame_line_left("👥 ПОЛЬЗОВАТЕЛИ", width, "center"),
            Visuals.frame_separator_left(width),
            Visuals.frame_line_left(f"Всего: {total_users}", width),
            Visuals.frame_bottom_left(width)
        ]

        text = f"<pre>{chr(10).join(lines)}</pre>"

        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")
    except Exception as e:
        logger.error(f"❌ Error in cmd_senseiuser: {e}", exc_info=True)
        await message.answer(f"{mention}\n\n❌ Ошибка получения данных.", parse_mode="HTML")


# ========== CALLBACK HANDLERS ==========
# Callback handlers have been moved to src/bot/handlers/callbacks.py