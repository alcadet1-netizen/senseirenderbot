"""🥷 Обработчики игры «Синкей-мафия»: /sm, /senseimafia и кнопки.

Роутер включён до user_router: игровые кнопки и анонимные письма Оригами
не должны перехватываться статическими триггерами чата.
"""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import CallbackQuery, Message

from src.core.config import settings
from src.core.container import Container
from src.domain import senseimafia as sm
from src.services.senseimafia_service import help_text, rules_text

logger = logging.getLogger(__name__)
router = Router(name="senseimafia")

# Русские алиасы подкоманд /sm.
ALIASES = {
    "start": "start", "старт": "start", "открыть": "start",
    "join": "join", "войти": "join", "вступить": "join",
    "leave": "leave", "выйти": "leave", "покинуть": "leave",
    "go": "go", "начать": "go", "играть": "go",
    "status": "status", "статус": "status",
    "stop": "stop", "стоп": "stop", "отмена": "stop", "отменить": "stop",
    "top": "top", "топ": "top",
    "me": "me", "моя": "me", "карта": "me", "мояроль": "me",
    "stats": "stats", "статистика": "stats", "мои": "stats",
    "roles": "roles", "роли": "roles", "роль": "roles",
    "rules": "rules", "правила": "rules",
    "help": "help", "помощь": "help", "хелп": "help",
    "setup": "setup", "состав": "setup", "пресет": "setup",
    "quick": "quick", "быстро": "quick", "быстрый": "quick",
    "cancel": "cancel",
    "kick": "kick", "кик": "kick", "исключить": "kick",
}


QUICK_TOKENS = frozenset({"quick", "быстро", "быстрый"})
SETUP_OFF_TOKENS = frozenset({"off", "сброс", "сбросить", "нет", "default"})


def resolve_sm_args(args: list[str]
                    ) -> tuple[str, int | None, str | None, bool]:
    """Разобрать аргументы /sm → (действие, минуты, ошибка, quick).

    /sm 10 и /sm start 10 — набор на 10 минут (1–60);
    /sm start quick — быстрый режим; без числа — стандартное окно.
    """
    raw = args[0].lower() if args else ""
    action = ALIASES.get(raw, "")
    minutes: int | None = None
    quick = False
    if raw and not action and raw.isdigit():
        action, minutes = "start", int(raw)
    if action == "start" and len(args) > 1:
        # Все хвостовые токены: /sm start 10 quick, /sm 10 quick, …
        for token in (t.lower() for t in args[1:]):
            if token in QUICK_TOKENS:
                quick = True
            elif token.isdigit():
                minutes = int(token)
            else:
                return "", None, (
                    "Длительность набора — целое число минут от 1 до 60 "
                    "или quick.\nНапример: /sm start 10, /sm start quick "
                    "или /sm 10."), False
    if minutes is not None and not 1 <= minutes <= 60:
        return "", None, (
            "Длительность набора — от 1 до 60 минут.\n"
            "Например: /sm 10 — набор на 10 минут."), False
    return action, minutes, None, quick


class DeadPlayerFilter(BaseFilter):
    """Текст уже выбывшего игрока в игровом чате.

    Мёртвым в чате игры не писать: окно последнего слова обслуживает
    service.handle_dead_message, остальное удаляется. Живые, зрители,
    команды (/…) и ЛС проходят мимо — фильтр False, цепочка продолжается.
    """

    async def __call__(self, message: Message, container: Container) -> bool:
        if not message.text or message.text.startswith("/"):
            return False
        chat = message.chat
        if chat.type not in ("group", "supergroup"):
            return False
        user = message.from_user
        if user is None or user.is_bot:
            return False
        game = container.senseimafia_service.get_game(chat.id)
        if game is None:
            return False
        player = sm.player_by_user(game, user.id)
        return player is not None and not player.alive


class OrigamiDraftFilter(BaseFilter):
    """Личное сообщение, пока Оригами ждёт текст анонимного письма.

    Фильтр обязателен: без него хендлер поглощал бы любые тексты в ЛС.
    """

    async def __call__(self, message: Message, container: Container) -> bool:
        if not message.text or message.text.startswith("/"):
            return False
        user = message.from_user
        if user is None or user.is_bot:
            return False
        return container.senseimafia_service.has_draft(user.id)


async def _is_chat_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    if user_id in settings.admin_ids:
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in ("administrator", "creator")
    except Exception as exc:
        logger.debug("senseimafia: admin check failed: %s", exc)
        return False


@router.message(Command("sm", "senseimafia"))
async def cmd_sm(message: Message, command: CommandObject,
                 container: Container, bot: Bot) -> None:
    service = container.senseimafia_service
    args = (command.args or "").strip().split()
    raw = args[0].lower() if args else ""
    action, minutes, parse_error, quick = resolve_sm_args(args)
    in_group = message.chat.type in ("group", "supergroup")
    user = message.from_user
    if user is None:
        return

    if parse_error:
        await message.answer(parse_error)
        return

    if raw and not action:
        await message.answer(
            f"Неизвестная подкоманда: <b>{raw}</b>\n\n" + help_text()
        )
        return

    if action == "":
        # Без аргументов — справка; в чате заодно показываем статус игры.
        text = help_text()
        game = service.get_game(message.chat.id)
        if in_group and game is not None:
            text += "\n\n" + service.status_text(message.chat.id)
        await message.answer(text)
        return

    if action == "help":
        await message.answer(help_text())
        return
    if action == "roles":
        from src.domain.senseimafia import roles_catalog
        await message.answer(roles_catalog())
        return
    if action == "rules":
        await message.answer(rules_text())
        return
    if action == "top":
        await message.answer(await service.top_text())
        return

    # Роль секретна: /sm me всегда отвечает карточкой в ЛС, из любого чата.
    if action == "me":
        await message.answer(await service.send_my_role(bot, user.id))
        return

    # Статус доступен и из ЛС бота — показывает партию, в которой состоит
    # игрок (без Mongo: читается из памяти сервиса).
    if action == "status":
        reply = (service.status_text(message.chat.id) if in_group
                 else service.status_for_user(user.id))
        await message.answer(reply)
        return

    # Личная статистика — из любого чата (один find_one по _id).
    if action == "stats":
        await message.answer(await service.my_stats_text(user.id))
        return

    # Игровые подкоманды работают только в группе.
    if not in_group:
        await message.answer(
            "Эта команда работает в игровом чате. Здесь доступны: "
            "/sm roles, /sm rules, /sm top, /sm me, /sm status, "
            "/sm stats."
        )
        return

    chat_id = message.chat.id

    if action == "setup":
        if len(args) > 1 and args[1].lower() in SETUP_OFF_TOKENS:
            reply = await service.set_setup(bot, chat_id, None)
        elif len(args) > 1:
            if args[1].isdigit():
                reply = await service.set_setup(bot, chat_id,
                                                int(args[1]))
            else:
                reply = ("Укажите размер стола: /sm setup 6 "
                         "(или /sm setup off).")
        else:
            reply = service.setup_text(chat_id)
    elif action == "quick":
        off = len(args) > 1 and args[1].lower() in SETUP_OFF_TOKENS
        reply = await service.set_quick(bot, chat_id, not off)
    elif action == "cancel":
        reply = await service.cancel_request(bot, chat_id, user.id)
    elif action == "kick":
        if len(args) < 2:
            reply = "Укажите игрока: /sm kick @username"
        else:
            reply = await service.kick(bot, chat_id, user.id, args[1])
    elif action == "start":
        if quick:
            # /sm start quick — быстрый режим для этой партии.
            await service.set_quick(bot, chat_id, True)
        reply = await service.open_lobby(
            bot, chat_id, user.id, user.full_name, user.username,
            join_seconds=(minutes * 60.0) if minutes else None)
    elif action == "join":
        reply = await service.join(
            bot, chat_id, user.id, user.full_name, user.username)
    elif action == "leave":
        reply = await service.leave(bot, chat_id, user.id)
    elif action == "go":
        reply = await service.start_now(bot, chat_id, user.id)
    elif action == "stop":
        game = service.get_game(chat_id)
        if game is None:
            reply = "Активной игры нет."
        elif user.id == game.started_by or await _is_chat_admin(
                bot, chat_id, user.id):
            reply = await service.stop(bot, chat_id)
        else:
            reply = "Остановить игру может организатор или админ чата."
    else:
        reply = (
            f"Неизвестная подкоманда: <b>{raw}</b>\n\n" + help_text()
        )
    await message.answer(reply)


@router.message(DeadPlayerFilter())
async def dead_player_message(message: Message, container: Container,
                              bot: Bot) -> None:
    """Мёртвым в игровом чате не писать: последнее слово или удаление."""
    try:
        await container.senseimafia_service.handle_dead_message(bot,
                                                                message)
    except Exception:
        logger.exception("senseimafia: dead message failed chat=%s",
                         message.chat.id)


@router.message(OrigamiDraftFilter(), F.chat.type == "private")
async def origami_text(message: Message, container: Container,
                       bot: Bot) -> None:
    """Текст анонимного письма Оригами из ЛС."""
    user = message.from_user
    if user is None:
        return
    reply = await container.senseimafia_service.submit_origami_text(
        bot, user.id, message.text or "")
    if reply:
        await message.answer(reply)


@router.callback_query(F.data.startswith("sm:"))
async def sm_callback(cb: CallbackQuery, container: Container,
                      bot: Bot) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 4:
        await cb.answer()
        return
    _, chat_s, code, arg_s = parts
    try:
        chat_id = int(chat_s)
        arg = int(arg_s)
    except ValueError:
        await cb.answer()
        return

    service = container.senseimafia_service
    user = cb.from_user
    if user is None:
        await cb.answer()
        return

    if code == "e":
        # Кнопка «🔁 Новая партия» на финальном сообщении.
        if cb.message is None or cb.message.chat.id != chat_id:
            await cb.answer("Игра уже не идёт.", show_alert=True)
            return
        reply = await service.restart_lobby(
            bot, chat_id, user.id, user.full_name, user.username)
        await cb.answer(reply[:190], show_alert=True)
        return

    if code == "j":
        # Кнопка «вступить» — только в сообщении набора.
        if cb.message is None or cb.message.chat.id != chat_id:
            await cb.answer("Игра уже не идёт.", show_alert=True)
            return
        try:
            reply = await service.join(
                bot, chat_id, user.id, user.full_name, user.username)
        except Exception:
            # Любая ошибка входа обязана быть видной, а не «тихим» кручением.
            logger.exception("senseimafia: join failed user=%s chat=%s",
                             user.id, chat_id)
            await cb.answer("Ошибка входа — попробуйте ещё раз.",
                            show_alert=True)
            return
        # Ответ алертом: вход в игру должен подтверждаться однозначно.
        await cb.answer(reply[:190], show_alert=True)
        return

    try:
        reply = await service.on_callback(
            bot, chat_id=chat_id, code=code, arg=arg,
            user_id=user.id, message=cb.message,
        )
    except Exception:
        logger.exception("senseimafia: callback failed data=%s", cb.data)
        await cb.answer("Ошибка обработки.", show_alert=True)
        return
    if reply:
        await cb.answer(reply[:190])
    else:
        await cb.answer()


__all__ = ["router"]
