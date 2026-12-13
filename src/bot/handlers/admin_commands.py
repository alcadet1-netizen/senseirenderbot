"""
🛡️ Обработчики админских команд.
"""

import time
import math
import html
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, MessageOriginChannel
import logging

logger = logging.getLogger(__name__)
from aiogram.fsm.context import FSMContext

from src.bot.filters import AdminFilter
from src.bot.states.govori import GovoriState
from src.core.config import settings
from src.core.container import Container
from src.core.visuals import Visuals
from src.bot.keyboards.broadcast import broadcast_menu_kb
from src.bot.keyboards.inline import VisualsCb
from src.texts.phrases import get_random_ban_phrase

router = Router(name="admin_commands")
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())


def get_admin_help() -> str:
    """Compatibility helper: complete untruncated catalogue."""
    from src.bot.admin_help import admin_help_pages
    return '\n\n'.join(admin_help_pages())


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    """Отмена текущего действия."""
    current_state = await state.get_state()
    if current_state is None:
        await message.answer("ℹ️ Нет активных действий для отмены.")
        return

    await state.clear()
    await message.answer("✅ Действие отменено.", parse_mode="HTML")


@router.message(Command("health", "status"))
async def cmd_health(message: Message, container: Container) -> None:
    """Проверка здоровья системы."""
    start = time.perf_counter()

    # MongoDB Check
    db_status = "❌"
    db_time = 0
    try:
        t0 = time.perf_counter()
        await container.mongo_client.database.command("ping")
        db_time = (time.perf_counter() - t0) * 1000
        db_status = "✅"
    except Exception as e:
        db_status = f"❌ ({str(e)})"

    total_time = (time.perf_counter() - start) * 1000

    msg = (
        f"<b>🏥 System Health</b>\n\n"
        f"🐘 <b>Database:</b> {db_status} <code>{db_time:.2f}ms</code>\n"
        f"⏱ <b>Total Check:</b> <code>{total_time:.2f}ms</code>"
    )
    await message.answer(msg, parse_mode="HTML")


@router.message(Command("backupnow"))
async def cmd_backupnow(message: Message, container: Container, bot) -> None:
    """Снапшот казны прямо сейчас + JSON-файл в этот чат (M0 без PITR)."""
    document = await container.backup_service.snapshot()
    data = container.backup_service.to_file_bytes(document)
    from aiogram.types import BufferedInputFile
    await message.answer_document(
        BufferedInputFile(data, filename=f"sensei-economy-{document['_id']}.json"),
        caption=(f"💾 Снапшот {document['_id']}\n"
                 f"👤 юзеров: {document['counts']['users']} · "
                 f"🏦 банков: {document['counts']['bank_docs']} · "
                 f"⚔️ эскроу: {document['counts']['escrows']} · "
                 f"🎟 билетов: {document['counts']['tickets']}"),
        parse_mode="HTML",
    )
    logger.info("Manual economy snapshot exported admin=%s", message.from_user.id)


@router.message(Command("emissionwatch"))
async def cmd_emission_watch(message: Message, container: Container) -> None:
    """Private, read-only view of the accounted emission counters."""
    if not message.from_user or message.from_user.id not in container.settings.admin_ids:
        return
    if message.chat.type != "private":
        await message.answer("Открой /emissionwatch в личном чате с ботом.")
        return
    from src.services.emission_watch import read_report, format_report
    try:
        report = await asyncio.wait_for(read_report(container.mongo_client.database), timeout=10)
    except Exception as exc:
        logger.warning("Emission watch command failed: %s", type(exc).__name__)
        await message.answer("Не удалось прочитать данные банка. Попробуй позже.", parse_mode=None)
        return
    await message.answer(format_report(report), parse_mode=None)


@router.message(Command("duelwatch"))
async def cmd_duel_watch(message: Message, container: Container) -> None:
    """Private read-only diagnostic; never refunds or decides duels."""
    if not message.from_user or message.from_user.id not in container.settings.admin_ids:
        return
    if message.chat.type != "private":
        await message.answer("Открой /duelwatch в личном чате с ботом.", parse_mode=None)
        return
    from src.services.duel_watch import read_old_reservations, format_old_reservations
    try:
        docs, more = await asyncio.wait_for(read_old_reservations(container.mongo_client.database), timeout=5)
    except Exception as exc:
        logger.warning('Duel watch read failed error_type=%s', type(exc).__name__)
        await message.answer('Не удалось прочитать резервы дуэлей. Их состояние неизвестно.', parse_mode=None)
        return
    await message.answer(format_old_reservations(docs, more), parse_mode=None)


# Process-local guard limits expensive scans; it is not a distributed lock.
_bank_diagnostic_lock = asyncio.Lock()
_bank_diagnostic_last = float("-inf")


@router.message(Command("bankdiagnose"))
async def cmd_bank_diagnose(message: Message, container: Container) -> None:
    """Private aggregate-only snapshot; no financial writes."""
    global _bank_diagnostic_last
    if not message.from_user or message.from_user.id not in container.settings.admin_ids:
        return
    if message.chat.type != "private":
        await message.answer("Открой /bankdiagnose в личном чате с ботом.", parse_mode=None)
        return
    if _bank_diagnostic_lock.locked() or time.monotonic() - _bank_diagnostic_last < 60:
        await message.answer("Сверка уже выполняется или недавно запускалась. Повтори через минуту.", parse_mode=None)
        return
    from src.services.bank_diagnostic import read_bank_diagnostic, format_bank_diagnostic
    async with _bank_diagnostic_lock:
        _bank_diagnostic_last = time.monotonic()
        try:
            report = await asyncio.wait_for(read_bank_diagnostic(container.mongo_client.database), timeout=15)
            text = format_bank_diagnostic(report)
        except Exception as exc:
            logger.warning('Bank diagnostic failed error_type=%s', type(exc).__name__)
            await message.answer('Не удалось получить согласованный снимок банка. Данные неизвестны; попробуй позже.', parse_mode=None)
            return
    await message.answer(text, parse_mode=None)


@router.message(Command("coinpreview"))
async def cmd_coin_preview(message: Message, container: Container) -> None:
    """Read-only plan from a snapshot; this is not an apply or stop command."""
    global _bank_diagnostic_last
    if not message.from_user or message.from_user.id not in container.settings.admin_ids:
        return
    if message.chat.type != "private":
        await message.answer("Открой /coinpreview в личном чате с ботом.", parse_mode=None)
        return
    parts = (message.text or '').split()
    if len(parts) != 2 or len(parts[1]) > 32:
        await message.answer("Укажи ожидаемую разницу из свежей /bankdiagnose: /coinpreview 396363.83", parse_mode=None)
        return
    if _bank_diagnostic_lock.locked() or time.monotonic() - _bank_diagnostic_last < 60:
        await message.answer("Сверка уже выполняется или недавно запускалась. Повтори через минуту.", parse_mode=None)
        return
    from src.services.bank_diagnostic import read_bank_diagnostic, format_correction_preview
    from src.services.emission_correction_plan import CorrectionPlanError
    async with _bank_diagnostic_lock:
        _bank_diagnostic_last = time.monotonic()
        try:
            report = await asyncio.wait_for(read_bank_diagnostic(
                container.mongo_client.database, expected_difference=parts[1]), timeout=15)
            text = format_correction_preview(report)
        except CorrectionPlanError:
            await message.answer('План не построен: данные некорректны, расхождение изменилось или коррекция уже существует. Ничего не изменено; проверь /bankdiagnose и обратись к оператору.', parse_mode=None)
            return
        except Exception as exc:
            logger.warning('Coin preview failed error_type=%s', type(exc).__name__)
            await message.answer('Не удалось получить снимок. Данные неизвестны; ничего не изменено.', parse_mode=None)
            return
    await message.answer(text, parse_mode=None)


@router.message(Command("bankhistory"))
async def cmd_bank_history(message: Message, container: Container) -> None:
    """Read-only aggregate of selected journal types, never individual records."""
    global _bank_diagnostic_last
    if not message.from_user or message.from_user.id not in container.settings.admin_ids:
        return
    if message.chat.type != "private":
        await message.answer("Открой /bankhistory в личном чате с ботом.", parse_mode=None)
        return
    if _bank_diagnostic_lock.locked() or time.monotonic() - _bank_diagnostic_last < 60:
        await message.answer("Сверка уже выполняется или недавно запускалась. Повтори через минуту.", parse_mode=None)
        return
    from src.services.bank_history import read_bank_history, format_bank_history
    async with _bank_diagnostic_lock:
        _bank_diagnostic_last = time.monotonic()
        try:
            since, now, rows = await asyncio.wait_for(read_bank_history(container.mongo_client.database), timeout=15)
            text = format_bank_history(since, now, rows)
        except Exception as exc:
            logger.warning('Bank history failed error_type=%s', type(exc).__name__)
            await message.answer('Не удалось прочитать историю. Данные неизвестны; попробуй позже.', parse_mode=None)
            return
    await message.answer(text, parse_mode=None)


@router.message(Command("senseichats", "chats", "группы"))
async def cmd_admin_chats(message: Message, container: Container):
    """Список групп, где есть бот (из активного мониторинга)."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{html.escape(message.from_user.full_name)}</b>"

    status_msg = await message.answer("⏳ Собираю информацию о чатах...")

    # Получаем ID чатов из MongoDB через сервис чат-активности
    chat_ids = await container.chat_activity_service.get_all_chat_ids()

    if not chat_ids:
        await status_msg.edit_text(f"{mention}\n\n📂 <b>Список чатов пуст</b>")
        return

    active_chats = []
    error_chats = []

    total = len(chat_ids)
    processed = 0

    for chat_id_bytes in chat_ids:
        processed += 1
        if processed % 10 == 0:
            try:
                await status_msg.edit_text(f"⏳ Обработано {processed}/{total}...")
            except:
                pass

        try:
            chat_id = int(chat_id_bytes)
            chat = await message.bot.get_chat(chat_id)

            invite_link = chat.invite_link or chat.username
            if not invite_link:
                # Попробуем создать или получить ссылку, если есть права (но лучше просто название)
                invite_link = "—"
            else:
                if chat.username:
                    invite_link = f"@{chat.username}"

            chat_title = chat.title or chat.full_name or "Unknown Chat"

            chat_info = {
                "id": chat_id,
                "title": chat_title,
                "type": chat.type,
                "members": await chat.get_member_count(),
                "link": invite_link
            }
            active_chats.append(chat_info)

        except Exception as e:
            err_str = str(e).lower()
            if "kicked" in err_str or "chat not found" in err_str:
                # Автоматически чистим мертвые чаты
                await container.chat_activity_service.remove_chat(chat_id)
                error_chats.append({"id": int(chat_id_bytes), "error": "Kicked/NotFound (Removed)"})
            else:
                error_chats.append({"id": int(chat_id_bytes), "error": str(e)})

    # Формируем отчет
    text = f"📂 <b>АКТИВНЫЕ ГРУППЫ ({len(active_chats)})</b>\n\n"

    for i, chat in enumerate(active_chats, 1):
        link_html = f"<a href='{chat['link']}'>{html.escape(chat['title'])}</a>" if chat['link'] != "—" else html.escape(chat['title'])
        text += f"{i}. {link_html} <code>{chat['id']}</code>\n"
        text += f"    👥 {chat['members']} уч. | {chat['type']}\n"

    if error_chats:
        text += f"\n{Visuals.random_warning_emoji()} <b>Ошибки доступа ({len(error_chats)}):</b>\n"
        for i, err in enumerate(error_chats[:10], 1):
            text += f"{i}. <code>{err['id']}</code>: {err['error']}\n"
        if len(error_chats) > 10:
            text += f"<i>...и еще {len(error_chats)-10}</i>"

    await status_msg.edit_text(text, parse_mode="HTML", disable_web_page_preview=True)


@router.message(Command("senseiadmin", "adminhelp"))
async def cmd_admin_help(message: Message) -> None:
    """Send bounded plain-text pages; no retry after an ambiguous send."""
    from src.bot.admin_help import admin_help_pages
    for page in admin_help_pages():
        await message.answer(page, parse_mode=None)


@router.message(Command("adminstats"))
async def cmd_admin_stats(message: Message, container: Container) -> None:
    """Статистика для админа."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{html.escape(message.from_user.full_name)}</b>"

    stats = await container.stats_service.get_admin_stats()

    text = f"""<pre>
┏━━━━━━━━━━━━━━━━━┓
   📊 СТАТИСТИКА
┗━━━━━━━━━━━━━━━━━┛
</pre>
<b>👥 Пользователи:</b> {stats['users']['total']:,}

<b>🏦 Банк:</b>
• Баланс: {stats['bank']['balance']:,.2f}
• Выдано: {stats['bank']['total_distributed']:,.2f}
• Собрано: {stats['bank']['total_collected']:,.2f}

<b>💰 В обороте:</b> {stats['circulation']:,.2f}
<b>🎫 Активных билетов:</b> {stats['tickets']['active']:,}
<b>💬 Всего сообщений:</b> {stats['messages']['total']:,}"""

    await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")


def _topticket_keyboard(page: int, total: int, page_size: int, owner_id: int) -> InlineKeyboardMarkup:
    buttons = []
    if page > 0:
        buttons.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"topticket:{page-1}:{owner_id}"))
    if (page + 1) * page_size < total:
        buttons.append(InlineKeyboardButton(text="➡️ Далее", callback_data=f"topticket:{page+1}:{owner_id}"))
    if not buttons:
        buttons.append(InlineKeyboardButton(text="↻ Обновить", callback_data=f"topticket:{page}:{owner_id}"))
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def _render_topticket(items: list[dict], page: int, total: int, page_size: int) -> str:
    if total == 0:
        return "🎫 <b>Нет активных билетов</b>"
    pages = (total + page_size - 1) // page_size
    lines = [f"🎫 <b>Владельцы билетов</b>\nСтраница {page+1}/{pages}\n"]
    start_idx = page * page_size
    for i, it in enumerate(items, start=1):
        num = start_idx + i
        uname = it.get("username") or f"User {it['user_id']}"
        lines.append(f"{num}. {uname} — {it['tickets']}")
    return "\n".join(lines)


@router.message(Command("topticket"))
async def cmd_topticket(message: Message, container: Container):
    page_size = 20
    page = 0
    data = await container.user_service.get_ticket_holders_paginated(page=page, page_size=page_size)
    text = _render_topticket(data["items"], page, data["total"], page_size)
    kb = _topticket_keyboard(page, data["total"], page_size, message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("topticket:"))
async def cb_topticket(cb: CallbackQuery, container: Container):
    parts = cb.data.split(":")
    if len(parts) < 3:
        try:
            await cb.answer("❌ Ошибка", show_alert=True)
        except TelegramBadRequest:
            pass
        return
    page = int(parts[1])
    owner_id = int(parts[2])
    if cb.from_user.id != owner_id:
        try:
            await cb.answer("⛔ Не для тебя", show_alert=True)
        except TelegramBadRequest:
            pass
        return
    page_size = 20
    data = await container.user_service.get_ticket_holders_paginated(page=page, page_size=page_size)
    text = _render_topticket(data["items"], page, data["total"], page_size)
    kb = _topticket_keyboard(page, data["total"], page_size, owner_id)
    try:
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        await cb.message.answer(text, parse_mode="HTML", reply_markup=kb)

    try:
        await cb.answer()
    except TelegramBadRequest:
        pass


@router.message(Command("doki", "доки"))
async def cmd_doki(message: Message, container: Container) -> None:
    """/доки — профиль пользователя: ответьте на его сообщение.

    Админская замена «посмотри профиль этого»: тот же рендер, что
    /mysensei у самого игрока, но для target из reply.
    """
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer(
            f"{Visuals.random_warning_emoji()} Ответьте на сообщение "
            "пользователя — покажу его профиль, как /mysensei.",
            parse_mode="HTML")
        return
    target = message.reply_to_message.from_user
    if target.is_bot:
        await message.answer("Это бот — профиль не показываю.",
                             parse_mode=None)
        return
    # Локальный импорт: user_commands не должен тянуть админский роутер.
    from src.bot.handlers.user_commands import show_profile
    await show_profile(message, container, target)


@router.message(Command("addcoin"))
async def cmd_add_coin(message: Message, container: Container):
    """Выдать монеты пользователю."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{html.escape(message.from_user.full_name)}</b>"

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение пользователя", parse_mode="HTML")
        return

    args = message.text.split()
    if len(args) < 2:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите количество: /addcoin 100", parse_mode="HTML")
        return

    try:
        amount = float(args[1])
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите корректное число", parse_mode="HTML")
        return

    target_user = message.reply_to_message.from_user

    try:
        result = await container.economy_service.admin_add_coins(
            user_id=target_user.id,
            amount=amount,
            admin_id=message.from_user.id
        )
    except Exception:
        logger.exception("Admin coin grant outcome could not be confirmed")
        await message.answer(
            f"{mention}\n\n{Visuals.random_warning_emoji()} Не удалось подтвердить результат выдачи. "
            "Проверьте баланс и журнал перед повтором команды.", parse_mode="HTML")
        return

    if result["success"]:
        target_username = target_user.username
        target_mention = f"@{target_username}" if target_username else f"<b>{html.escape(target_user.full_name)}</b>"
        await message.answer(
            f"{mention}\n\n✅ Выдано <b>{amount:,.2f}</b> монет пользователю {target_mention}",
            parse_mode="HTML"
        )
    else:
        await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка')}", parse_mode="HTML")


@router.message(Command("amnistia"))
async def cmd_amnistia(message: Message, container: Container):
    """Амнистия: разбанить всех пользователей."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{html.escape(message.from_user.full_name)}</b>"

    result = await container.moderation_service.unban_all_users()
    count = result.get("affected", 0)

    await message.answer(
        f"{mention}\n\n✅ Амнистия выполнена\nРазбанено пользователей: <b>{count}</b>",
        parse_mode="HTML"
    )


@router.message(Command("unban_channels"))
async def cmd_unban_channels(message: Message, container: Container):
    """Report why ambiguous historical bans cannot be refunded in bulk."""
    # Historical channel and group autobans share the same reason and cannot
    # be distinguished safely. Never refund every group exit as a channel exit.
    await message.answer(
        "Автоматический возврат отключён: старые выходы из чата и отписки "
        "от канала нельзя надёжно различить. Нужна индивидуальная проверка.",
        parse_mode=None,
    )


@router.message(Command("addxp"))
async def cmd_add_xp(message: Message, container: Container):
    """Выдать XP пользователю."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{html.escape(message.from_user.full_name)}</b>"

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение пользователя", parse_mode="HTML")
        return

    args = message.text.split()
    if len(args) < 2:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите количество: /addxp 100", parse_mode="HTML")
        return

    try:
        amount = int(args[1])
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите корректное число", parse_mode="HTML")
        return

    target_user = message.reply_to_message.from_user

    result = await container.economy_service.admin_add_xp(
        user_id=target_user.id,
        amount=amount,
        admin_id=message.from_user.id
    )

    if result["success"]:
        target_username = target_user.username
        target_mention = f"@{target_username}" if target_username else f"<b>{target_user.full_name}</b>"
        text = f"✅ Выдано <b>{amount:,}</b> XP пользователю {target_mention}"

        if result.get("level_up"):
            old_level, new_level, level_name = result["level_up"]
            text += f"\n\n⚡ <b>LEVEL UP!</b> → {new_level} ({level_name})"

        await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")
    else:
        await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка')}", parse_mode="HTML")


@router.message(Command("addticket"))
async def cmd_add_ticket(message: Message, container: Container):
    """Выдать билет(ы) пользователю."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение пользователя", parse_mode="HTML")
        return

    target_user = message.reply_to_message.from_user

    # Parse count argument (default to 1)
    args = message.text.split()
    count = 1
    if len(args) > 1:
        try:
            count = int(args[1])
            if count <= 0:
                await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите положительное число: /addticket 5", parse_mode="HTML")
                return
            if count > 100:  # Reasonable limit to prevent abuse
                await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Слишком большое количество билетов (макс. 100)", parse_mode="HTML")
                return
        except ValueError:
            await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите корректное число: /addticket 5", parse_mode="HTML")
            return

    # Issue tickets one by one
    issued_tickets = []
    for i in range(count):
        result = await container.lottery_service.admin_add_ticket(
            user_id=target_user.id,
            admin_id=message.from_user.id
        )

        if not result["success"]:
            # If any ticket fails, report error and stop
            await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка выдачи билета')}", parse_mode="HTML")
            return

        issued_tickets.append(result["ticket_code"])

    # Success - report how many tickets were issued
    target_username = target_user.username
    target_mention = f"@{target_username}" if target_username else f"<b>{target_user.full_name}</b>"

    if count == 1:
        await message.answer(
            f"{mention}\n\n✅ Выдан билет <code>{issued_tickets[0]}</code> "
            f"пользователю {target_mention}",
            parse_mode="HTML"
        )
    else:
        await message.answer(
            f"{mention}\n\n✅ Выдано <b>{count}</b> билетов пользователю {target_mention}",
            parse_mode="HTML"
        )


@router.message(Command("addkatana"))
async def cmd_add_katana(message: Message, container: Container) -> None:
    """Выдать катану пользователю."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение пользователя", parse_mode="HTML")
        return

    args = message.text.split()
    if len(args) < 2:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите длину катаны (см): /addkatana 25.5", parse_mode="HTML")
        return

    try:
        length = float(args[1])
        if length <= 0:
            raise ValueError()
    except ValueError:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Укажите корректное число", parse_mode="HTML")
        return

    target_user = message.reply_to_message.from_user

    result = await container.user_service.admin_add_katana(
        user_id=target_user.id,
        length=length,
        admin_id=message.from_user.id
    )

    if result["success"]:
        target_username = target_user.username
        target_mention = f"@{target_username}" if target_username else f"<b>{target_user.full_name}</b>"
        await message.answer(
            f"{mention}\n\n✅ Пользователю {target_mention} выдана катана длиной <b>{length} см</b>",
            parse_mode="HTML"
        )
    else:
        await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка')}", parse_mode="HTML")


@router.message(Command("ticketburn"))
async def cmd_burn_tickets(message: Message, container: Container):
    """Сжечь все билеты пользователя."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение пользователя", parse_mode="HTML")
        return

    target_user = message.reply_to_message.from_user

    result = await container.lottery_service.admin_burn_user_tickets(
        user_id=target_user.id,
        admin_id=message.from_user.id
    )

    if result["success"]:
        target_username = target_user.username
        target_mention = f"@{target_username}" if target_username else f"<b>{target_user.full_name}</b>"
        await message.answer(
            f"{mention}\n\n{Visuals.random_fire_emoji()} Сожжено билетов: <b>{result['burned_count']}</b> "
            f"у пользователя {target_mention}",
            parse_mode="HTML"
        )
    else:
        await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка')}", parse_mode="HTML")


@router.message(Command("bonussensei"))
async def cmd_bonus_sensei(message: Message, container: Container):
    """Розыгрыш билетов."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    if message.chat.type not in ('group', 'supergroup'):
        await message.answer('Запусти розыгрыш в том чате, участники которого должны участвовать.')
        return
    args = message.text.split()

    winners_count = 1
    if len(args) > 1:
        try:
            winners_count = max(1, min(10, int(args[1])))
        except ValueError:
            pass

    try:
        winners = await container.lottery_service.run_lottery(
            winners_count, chat_id=message.chat.id, bot=message.bot)
    except Exception as exc:
        logger.warning('Lottery failed chat=%s error_type=%s', message.chat.id, type(exc).__name__)
        await message.answer('Не удалось завершить розыгрыш. Проверь права бота и доступность Telegram и базы; перед повтором проверь состояние билетов.')
        return

    if not winners:
        await message.answer(f"{mention}\n\n❌ В этом чате нет участников с активными билетами!", parse_mode="HTML")
        return

    text = "<b>🎰 РОЗЫГРЫШ ЗАВЕРШЁН!</b>\n\n<b>Победители:</b>\n"

    for i, winner in enumerate(winners, 1):
        if winner.get("username"):
            mention = f"@{winner['username']}"
        else:
            mention = f"<b>{html.escape(winner.get('full_name', 'User'))}</b>"

        text += f"\n{i}. {mention} — <code>{html.escape(winner['ticket_code'])}</code>"

    text += f"\n\n<i>{Visuals.random_fire_emoji()} Билеты сожжены</i>"

    # Отправляем сообщение без удаления
    await message.bot.send_message(message.chat.id, text, parse_mode="HTML")


@router.message(Command("banlist"))
async def cmd_ban_list(message: Message, container: Container):
    """Список забаненных."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    banned = await container.moderation_service.get_banned_users()

    if not banned:
        await message.answer(f"{mention}\n\n✅ Нет забаненных пользователей", parse_mode="HTML")
        return

    text = "<b>⛔ Забаненные:</b>\n\n"

    for user in banned[:20]:
        text += f"• <code>{user['user_id']}</code> — {user['username']}\n"
        text += f"  <i>{user['reason']}</i>\n"

    if len(banned) > 20:
        text += f"\n<i>...и ещё {len(banned) - 20}</i>"

    await message.answer(f"{mention}\n\n{text}", parse_mode="HTML")


@router.message(Command("бан", "ban"))
async def cmd_ban(message: Message, container: Container):
    """Забанить пользователя."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    args = message.text.split()

    target_user_id = None
    reason = "Нарушение правил"

    # Check reply
    if message.reply_to_message and message.reply_to_message.from_user:
        target_user_id = message.reply_to_message.from_user.id
        if len(args) > 1:
            reason = " ".join(args[1:])
    elif len(args) > 1:
        try:
            target_user_id = int(args[1])
            if len(args) > 2:
                reason = " ".join(args[2:])
        except ValueError:
            pass

    if not target_user_id:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение или укажите ID: /ban 123456789 причина", parse_mode="HTML")
        return

    result = await container.moderation_service.ban_user(
        user_id=target_user_id,
        reason=reason,
        confiscate_coins=True
    )
    if result.get('success'):
        # Confiscated coins are part of the bank dashboard; do not keep a
        # pre-ban snapshot for up to a minute.
        stats = getattr(container, 'stats_service', None)
        invalidate = getattr(stats, 'invalidate', None)
        if invalidate is not None:
            invalidate()

    # Try to ban in Telegram chat
    tg_ban_status = ""
    try:
        await message.bot.ban_chat_member(chat_id=message.chat.id, user_id=target_user_id)
        tg_ban_status = "\n🔨 <b>Пользователь исключен из чата</b>"
    except Exception as e:
        logger.warning(f"Failed to kick user {target_user_id}: {e}")
        tg_ban_status = f"\n{Visuals.random_warning_emoji()} <i>Не удалось исключить из чата (нет прав?)</i>"

    if result["success"]:
        target_username = result.get('username')
        target_mention = f"@{target_username}" if target_username else f"<b>User {target_user_id}</b>"

        ban_text = get_random_ban_phrase(target_mention)

        await message.answer(
            f"{mention}\n\n"
            f"⛔ <b>БАН</b>\n\n"
            f"{ban_text}\n"
            f"<i>Причина: {reason}</i>\n"
            f"Конфисковано: {result.get('confiscated', 0):,.2f} монет"
            f"{tg_ban_status}",
            parse_mode="HTML"
        )
    else:
        await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка')}", parse_mode="HTML")


@router.message(Command("разбанить", "unban"))
async def cmd_unban(message: Message, container: Container):
    """Разбанить пользователя."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    args = message.text.split()
    user_id = None

    # 1. Reply
    if message.reply_to_message and message.reply_to_message.from_user:
        user_id = message.reply_to_message.from_user.id

    # 2. Argument
    elif len(args) > 1:
        input_value = args[1]

        # Check if username
        if input_value.startswith("@"):
            user_data = await container.user_service.get_user_by_username(input_value)
            if user_data:
                user_id = user_data["id"]
            else:
                await message.answer(f"{mention}\n\n❌ Пользователь {input_value} не найден в базе", parse_mode="HTML")
                return
        else:
            try:
                user_id = int(input_value)
            except ValueError:
                await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Некорректный ID или username", parse_mode="HTML")
                return

    if not user_id:
        await message.answer(f"{mention}\n\n{Visuals.random_warning_emoji()} Ответьте на сообщение или укажите ID/username: /unban @user", parse_mode="HTML")
        return

    result = await container.moderation_service.unban_user(user_id)

    # Try to unban in Telegram chat
    tg_unban_status = ""
    try:
        await message.bot.unban_chat_member(chat_id=message.chat.id, user_id=user_id, only_if_banned=True)
        tg_unban_status = "\n🔓 <b>Пользователь разблокирован в чате</b>"
    except Exception as e:
        logger.warning(f"Failed to unban user {user_id} in chat: {e}")
        # If specific error "User is not banned", we can ignore it or show a different message
        # But for now we just don't show success status for TG unban

    if result["success"]:
        await message.answer(f"{mention}\n\n✅ Пользователь разбанен{tg_unban_status}", parse_mode="HTML")
    else:
        await message.answer(f"{mention}\n\n❌ {result.get('error', 'Ошибка')}", parse_mode="HTML")


@router.message(Command("senseimuteon", "addmute", "mute"))
async def cmd_sensei_mute_on(message: Message, container: Container):
    """Замьютить пользователя (по нику или реплаю)."""
    args = message.text.split()[1:]
    reply = message.reply_to_message
    if reply and (not reply.from_user or reply.sender_chat):
        await message.answer('Нужен ответ на сообщение пользователя, не канала.')
        return
    if not reply and not args:
        await message.answer('Пример: /senseimuteon @username 1 или ответ на сообщение: /senseimuteon 1. Без срока — бессрочно.')
        return
    duration = args if reply else args[1:]
    try:
        hours = float(duration[0]) if duration else 0
        if len(duration) > 1 or not math.isfinite(hours) or hours < 0:
            raise ValueError
        until = datetime.now(timezone.utc) + timedelta(hours=hours) if hours else None
    except (ValueError, OverflowError):
        await message.answer('Укажи срок в часах, например 1. Мут не установлен.')
        return
    if reply:
        name = reply.from_user.full_name
        result = await container.moderation_service.mute_user(reply.from_user.id, muted_by=message.from_user.id, until=until)
    else:
        name = args[0]
        result = await container.moderation_service.mute_user_by_username(name, hours=hours, muted_by=message.from_user.id)
    term = f'на {hours:g} ч' if hours else 'бессрочно'
    await message.answer(f'🔇 {name}: мут {term}.' if result['success'] else result['error'], parse_mode=None)


@router.message(Command("senseimuteoff", "offmute", "unmute"))
async def cmd_sensei_mute_off(message: Message, container: Container):
    args = message.text.split()[1:]
    reply = message.reply_to_message
    if reply and reply.from_user and not reply.sender_chat and not args:
        name = reply.from_user.full_name
        result = await container.moderation_service.unmute_user(reply.from_user.id)
    elif not reply and len(args) == 1:
        name = args[0]
        result = await container.moderation_service.unmute_user_by_username(name)
    else:
        await message.answer('Используй /senseimuteoff @username или ответь /senseimuteoff на сообщение пользователя.')
        return
    await message.answer(f'🔊 {name}: мут снят.' if result['success'] else result['error'], parse_mode=None)


@router.message(Command("senseinewseasons"))
async def cmd_new_season(message: Message, container: Container):
    """Новый сезон."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    await message.answer(f"{mention}\n\n⏳ Запуск нового сезона...", parse_mode="HTML")

    result = await container.stats_service.reset_new_season()

    if result["success"]:
        await message.answer(
            f"{mention}\n\n🌸 <b>НОВЫЙ СЕЗОН!</b>\n\n"
            f"Сброшено билетов: {result['tickets_burned']}\n"
            f"Обновлено пользователей: {result['users_reset']}\n\n"
            f"🗡️ Катаны сохранены!",
            parse_mode="HTML"
        )
    else:
        await message.answer(f"{mention}\n\n❌ Ошибка сброса сезона", parse_mode="HTML")


@router.message(Command("senseisansara"))
async def cmd_sansara(message: Message, container: Container):
    """Полный сброс."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{message.from_user.full_name}</b>"

    await message.answer(f"{mention}\n\n⏳ Запуск полного сброса...", parse_mode="HTML")

    result = await container.stats_service.reset_sansara()

    if result["success"]:
        await message.answer(
            f"{mention}\n\n🔄 <b>САНСАРА ЗАВЕРШЕНА</b>\n\n"
            f"Сброшено билетов: {result['tickets_burned']}\n"
            f"Обновлено пользователей: {result['users_reset']}\n\n"
            f"🗡️ Катаны сохранены!",
            parse_mode="HTML"
        )
    else:
        await message.answer(f"{mention}\n\n❌ Ошибка сброса", parse_mode="HTML")


@router.message(Command("govori"))
async def cmd_govori(message: Message, state: FSMContext):
    """Рассылка сообщения от имени бота."""
    if message.chat.type != "private":
        await message.delete()
        await message.answer(f"{Visuals.random_warning_emoji()} Эта команда работает только в личных сообщениях боту.", parse_mode="HTML")
        return

    # Собираем список чатов
    chats = set()
    if settings.main_chat_id:
        chats.add(settings.main_chat_id)
    if settings.allowed_chats:
        chats.update(settings.allowed_chats)
    chats.discard(0)

    if not chats:
        await message.answer("❌ Нет настроенных групп для рассылки.")
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[])

    # Кнопка для всех чатов
    keyboard.inline_keyboard.append([
        InlineKeyboardButton(text="📢 Во все чаты", callback_data="govori_select:all")
    ])

    for chat_id in chats:
        try:
            chat_info = await message.bot.get_chat(chat_id)
            title = chat_info.title or f"Chat {chat_id}"
        except Exception:
            title = f"Chat {chat_id}"

        keyboard.inline_keyboard.append([
            InlineKeyboardButton(text=f"💬 {title}", callback_data=f"govori_select:{chat_id}")
        ])

    keyboard.inline_keyboard.append([
        InlineKeyboardButton(text="❌ Отмена", callback_data="govori_select:cancel")
    ])

    await state.set_state(GovoriState.waiting_for_chat_selection)
    await message.answer(
        "📢 <b>Режим вещания</b>\n\n"
        "Выберите чат для отправки сообщения:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@router.callback_query(GovoriState.waiting_for_chat_selection, F.data.startswith("govori_select:"))
async def process_govori_chat_selection(callback: CallbackQuery, state: FSMContext):
    action = callback.data.split(":")[1]

    if action == "cancel":
        await state.clear()
        await callback.message.edit_text("✅ Вещание отменено.")
        return

    await state.update_data(target_chat_id=action)
    await state.set_state(GovoriState.waiting_for_content)

    target_text = "во все чаты" if action == "all" else "в выбранный чат"

    await callback.message.edit_text(
        f"✍️ <b>Отправка {target_text}</b>\n\n"
        "Отправьте сообщение (текст, фото, видео), и я перешлю его.\n\n"
        "<i>Для отмены введите /cancel</i>",
        parse_mode="HTML"
    )


@router.message(GovoriState.waiting_for_content)
async def process_govori_content(message: Message, state: FSMContext, container: Container):
    """Обработка контента для рассылки."""
    if message.text and (message.text == "❌ Отмена" or message.text.startswith("/cancel")):
        await state.clear()
        await message.answer("✅ Вещание отменено.", reply_markup=None)
        return

    data = await state.get_data()
    target = data.get("target_chat_id", "all")

    # Собираем список чатов
    chats = set()
    if target == "all":
        if settings.main_chat_id:
            chats.add(settings.main_chat_id)
        if settings.allowed_chats:
            chats.update(settings.allowed_chats)
        chats.discard(0)
    else:
        try:
            chats.add(int(target))
        except ValueError:
            pass

    if not chats:
        await message.answer("❌ Нет чатов для отправки.")
        await state.clear()
        return

    await message.answer(f"⏳ Начинаю рассылку в {len(chats)} чатов...", reply_markup=None)

    # Determine if message is a forward from a channel to preserve buttons
    is_channel_forward = False
    src_chat_id = None
    src_message_id = None

    if message.forward_origin and isinstance(message.forward_origin, MessageOriginChannel):
        is_channel_forward = True
        src_chat_id = message.forward_origin.chat.id
        src_message_id = message.forward_origin.message_id

    success = 0
    failed = 0

    for chat_id in chats:
        try:
            sent = False
            # Try to copy from original channel if it's a forward (to keep buttons)
            if is_channel_forward:
                try:
                    await message.bot.copy_message(
                        chat_id=chat_id,
                        from_chat_id=src_chat_id,
                        message_id=src_message_id
                    )
                    sent = True
                except Exception as e:
                    logger.warning(f"Failed to copy from original channel {src_chat_id} to {chat_id}: {e}")

            # Fallback to normal copy if not sent yet
            if not sent:
                await message.copy_to(chat_id)

            success += 1
            # Небольшая задержка чтобы не спамить слишком быстро
            await asyncio.sleep(0.5)
        except Exception as e:
            failed += 1
            # Логируем ошибку
            logger.error(f"❌ Failed to send to {chat_id}: {e}")
            await message.answer(f"⚠️ Ошибка отправки в {chat_id}: {e}")
            pass

    await state.clear()
    await message.answer(
        f"✅ <b>Рассылка завершена!</b>\n\n"
        f"Успешно: {success}\n"
        f"Ошибок: {failed}",
        parse_mode="HTML"
    )


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, container: Container):
    """Рассылка."""
    username = message.from_user.username
    mention = f"@{username}" if username else f"<b>{html.escape(message.from_user.full_name)}</b>"

    cnt = await container.broadcast_service.get_count()
    await message.answer(
        f"{mention}\n\n📢 <b>Рассылка</b>\n\n👥 Получателей: <b>{cnt}</b>",
        reply_markup=broadcast_menu_kb(message.from_user.id),
        parse_mode="HTML"
    )


@router.message(Command("senseivisual"))
async def cmd_sensei_visual(message: Message):
    """Меню настройки визуала."""
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="1. Старый стиль (Рамки)", callback_data=VisualsCb(action="keep", user_id=message.from_user.id).pack())],
        [InlineKeyboardButton(text="2. Новый стиль (Clean)", callback_data=VisualsCb(action="clean", user_id=message.from_user.id).pack())],
        [InlineKeyboardButton(text="3. Crypto Bot (Mobile)", callback_data=VisualsCb(action="crypto", user_id=message.from_user.id).pack())],
    ])

    style_map = {
        "classic": "Старый (С рамками)",
        "clean": "Clean (Без рамок)",
        "crypto": "Crypto Bot (Mobile)"
    }
    current_style = style_map.get(Visuals.STYLE, "Неизвестно")

    await message.answer(
        f"🎨 <b>Настройка визуала</b>\n\n"
        f"Текущий стиль: <b>{current_style}</b>\n\n"
        f"Выберите стиль оформления уведомлений:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@router.callback_query(VisualsCb.filter())
async def cb_visuals(query: CallbackQuery, callback_data: VisualsCb):
    if query.from_user.id != callback_data.user_id:
        await query.answer("⛔ Это не твое меню!", show_alert=True)
        return

    style_name = ""
    if callback_data.action == "keep":
        Visuals.STYLE = "classic"
        style_name = "Старый (С рамками)"
    elif callback_data.action == "clean":
        Visuals.STYLE = "clean"
        style_name = "Clean (Без рамок)"
    elif callback_data.action == "crypto":
        Visuals.STYLE = "crypto"
        style_name = "Crypto Bot (Mobile)"

    # Save to MongoDB
    try:
        container = query.bot.container
        await container.mongo_client.database.settings.update_one(
            {"_id": "visual_style"},
            {"$set": {"value": Visuals.STYLE}},
            upsert=True
        )
    except Exception as e:
        logging.getLogger(__name__).warning(f"Failed to save visual style to DB: {e}")

    await query.answer(f"✅ Стиль изменен на: {style_name}")

    # Update message
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="1. Старый стиль (Рамки)", callback_data=VisualsCb(action="keep", user_id=callback_data.user_id).pack())],
        [InlineKeyboardButton(text="2. Новый стиль (Clean)", callback_data=VisualsCb(action="clean", user_id=callback_data.user_id).pack())],
        [InlineKeyboardButton(text="3. Crypto Bot (Mobile)", callback_data=VisualsCb(action="crypto", user_id=callback_data.user_id).pack())],
    ])

    try:
        await query.message.edit_text(
            f"🎨 <b>Настройка визуала</b>\n\n"
            f"Текущий стиль: <b>{style_name}</b>\n\n"
            f"Выберите стиль оформления уведомлений:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    except Exception:
        pass