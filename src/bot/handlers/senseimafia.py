"""🥷 Обработчики игры «Сенсей Мафия»: /sm, /senseimafia и кнопки.

Роутер включён до user_router: игровые кнопки и анонимные письма Оригами
не должны перехватываться статическими триггерами чата.
"""

from __future__ import annotations

import logging
import re

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import CallbackQuery, Message

from src.core.config import settings
from src.core.container import Container
from src.domain import senseimafia as sm
from src.domain.senseimafia.i18n import (
    DEFAULT_LANG,
    normalize_lang,
    t,
)
from src.services.senseimafia_service import help_text, rules_text

logger = logging.getLogger(__name__)
router = Router(name="senseimafia")


def _user_lang(user) -> str:
    """Язык клиента Telegram (безопасно для любых объектов user)."""
    return normalize_lang(getattr(user, "language_code", None))


def _lang_for(service, chat_id: int, user) -> str:
    """Язык ответа: язык партии в чате → язык клиента Telegram → ru."""
    game = service.get_game(chat_id)
    if game is not None:
        return game.lang
    code = getattr(user, "language_code", None)
    return normalize_lang(code) if code else DEFAULT_LANG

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
    "lang": "lang", "язык": "lang", "language": "lang",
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
        for token in (a.lower() for a in args[1:]):
            if token in QUICK_TOKENS:
                quick = True
            elif token.isdigit():
                minutes = int(token)
            else:
                return "", None, "cmd_duration_bad", False
    if minutes is not None and not 1 <= minutes <= 60:
        return "", None, "cmd_duration_range", False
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
    lang = _lang_for(service, message.chat.id, user)

    if parse_error:
        await message.answer(t(lang, parse_error))
        return

    if raw and not action:
        await message.answer(
            t(lang, "unknown_sub", cmd=raw) + "\n\n" + help_text(lang)
        )
        return

    if action == "":
        # Без аргументов — справка; в чате заодно показываем статус игры.
        text = help_text(lang)
        game = service.get_game(message.chat.id)
        if in_group and game is not None:
            text += "\n\n" + service.status_text(message.chat.id)
        await message.answer(text)
        return

    if action == "help":
        await message.answer(help_text(lang))
        return
    if action == "roles":
        from src.domain.senseimafia import roles_catalog
        await message.answer(roles_catalog(lang))
        return
    if action == "rules":
        await message.answer(rules_text(lang))
        return
    if action == "top":
        await message.answer(await service.top_text(lang))
        return

    # Роль секретна: /sm me всегда отвечает карточкой в ЛС, из любого чата.
    if action == "me":
        await message.answer(
            await service.send_my_role(bot, user.id, lang))
        return

    # Статус доступен и из ЛС бота — показывает партию, в которой состоит
    # игрок (без Mongo: читается из памяти сервиса).
    if action == "status":
        if not in_group:
            reply = service.status_for_user(user.id, lang)
        elif service.get_game(message.chat.id) is None:
            # В этом чате партии нет — статус на языке клиента.
            reply = t(lang, "status_none")
        else:
            reply = service.status_text(message.chat.id)
        await message.answer(reply)
        return

    # Язык интерфейса партии: /sm lang [ru|en] (организатор).
    if action == "lang":
        want = args[1].lower() if len(args) > 1 else ""
        # В ЛС работает личный переключатель; в чате — см. ниже.
        if not in_group:
            if not want:
                await message.answer(
                    service.lang_status(message.chat.id, user.id,
                                        _user_lang(user)) + "\n"
                    + t(lang, "lang_usage"))
                return
            if want not in ("ru", "en"):
                await message.answer(t(lang, "lang_bad") + "\n"
                                     + t(lang, "lang_usage"))
                return
            game = service.find_user_game(user.id)
            if game is None:
                await message.answer(
                    service.lang_status(message.chat.id, user.id,
                                        _user_lang(user)) + "\n"
                    + t(lang, "lang_usage"))
                return
            await message.answer(await service.set_my_lang(
                bot, game.chat_id, user.id, want))
            return
        game = service.get_game(message.chat.id)
        if not want:
            # Без аргументов — текущие языки, а не ошибка.
            await message.answer(
                service.lang_status(message.chat.id, user.id,
                                    _user_lang(user)) + "\n"
                + t(lang, "lang_usage"))
            return
        if want not in ("ru", "en"):
            await message.answer(t(lang, "lang_bad") + "\n"
                                 + t(lang, "lang_usage"))
            return
        # Организатор меняет язык чата (общие окна); любой игрок — свой
        # личный интерфейс (подсказки, карточки, тосты).
        if game is not None and user.id != game.started_by:
            reply = await service.set_my_lang(
                bot, message.chat.id, user.id, want, lang=lang)
        elif game is not None:
            reply = await service.set_lang(
                bot, message.chat.id, user.id, want, lang=lang)
        else:
            # В этом чате партии нет: если игрок состоит в партии в
            # другом месте — переключаем его личный язык там.
            elsewhere = service.find_user_game(user.id)
            if elsewhere is not None:
                reply = await service.set_my_lang(
                    bot, elsewhere.chat_id, user.id, want, lang=lang)
            else:
                reply = await service.set_lang(
                    bot, message.chat.id, user.id, want, lang=lang)
        await message.answer(reply)
        return

    # Личная статистика — из любого чата (один find_one по _id).
    if action == "stats":
        await message.answer(
            await service.my_stats_text(user.id, lang))
        return

    # Игровые подкоманды работают только в группе.
    if not in_group:
        await message.answer(t(lang, "dm_only"))
        return

    chat_id = message.chat.id

    if action == "setup":
        if len(args) > 1 and args[1].lower() in SETUP_OFF_TOKENS:
            reply = await service.set_setup(bot, chat_id, None,
                                            lang=lang)
        elif len(args) > 1:
            if args[1].isdigit():
                reply = await service.set_setup(bot, chat_id,
                                                int(args[1]),
                                                lang=lang)
            else:
                reply = t(lang, "setup_size_hint")
        else:
            reply = service.setup_text(chat_id, lang)
    elif action == "quick":
        off = len(args) > 1 and args[1].lower() in SETUP_OFF_TOKENS
        reply = await service.set_quick(bot, chat_id, not off,
                                        lang=lang)
    elif action == "cancel":
        reply = await service.cancel_request(bot, chat_id, user.id,
                                              lang=lang)
    elif action == "kick":
        if len(args) < 2:
            reply = t(lang, "kick_usage")
        else:
            reply = await service.kick(bot, chat_id, user.id, args[1],
                                       lang=lang)
    elif action == "start":
        if quick:
            # /sm start quick — быстрый режим для этой партии.
            await service.set_quick(bot, chat_id, True)
        reply = await service.open_lobby(
            bot, chat_id, user.id, user.full_name, user.username,
            join_seconds=(minutes * 60.0) if minutes else None,
            lang=_user_lang(user))
    elif action == "join":
        reply = await service.join(
            bot, chat_id, user.id, user.full_name, user.username,
            lang=_user_lang(user))
    elif action == "leave":
        reply = await service.leave(bot, chat_id, user.id, lang=lang)
    elif action == "go":
        reply = await service.start_now(bot, chat_id, user.id,
                                        lang=lang)
    elif action == "stop":
        game = service.get_game(chat_id)
        if game is None:
            reply = t(lang, "stop_none")
        elif user.id == game.started_by or await _is_chat_admin(
                bot, chat_id, user.id):
            reply = await service.stop(bot, chat_id, lang=lang)
        else:
            reply = t(lang, "stop_org")
    else:
        reply = (
            t(lang, "unknown_sub", cmd=raw) + "\n\n" + help_text(lang)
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
        bot, user.id, message.text or "",
        lang=_lang_for(container.senseimafia_service, message.chat.id,
                       user))
    if reply:
        await message.answer(reply)


@router.callback_query(F.data.startswith("sm:"))
def _alert_text(reply: str) -> str:
    """Текст для cb.answer: алерты Telegram — плоские, без HTML.

    Служебная разметка (премиум-эмодзи <a href=...>) показалась бы в
    алерте буквально — вырезаем теги, содержимое остаётся.
    """
    return re.sub(r"<[^>]+>", "", reply)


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
            await cb.answer(t(_lang_for(service, chat_id, user),
                              "cb_game_over"), show_alert=True)
            return
        reply = await service.restart_lobby(
            bot, chat_id, user.id, user.full_name, user.username,
            lang=_user_lang(user))
        await cb.answer(_alert_text(reply)[:190], show_alert=True)
        return

    if code == "j":
        # Кнопка «вступить» — только в сообщении набора.
        if cb.message is None or cb.message.chat.id != chat_id:
            await cb.answer(t(_lang_for(service, chat_id, user),
                              "cb_game_over"), show_alert=True)
            return
        try:
            reply = await service.join(
                bot, chat_id, user.id, user.full_name, user.username,
                lang=_user_lang(user))
        except Exception:
            # Любая ошибка входа обязана быть видной, а не «тихим» кручением.
            logger.exception("senseimafia: join failed user=%s chat=%s",
                             user.id, chat_id)
            await cb.answer(t(_lang_for(service, chat_id, user),
                              "join_error"), show_alert=True)
            return
        # Ответ алертом: вход в игру должен подтверждаться однозначно.
        await cb.answer(_alert_text(reply)[:190], show_alert=True)
        return

    try:
        reply = await service.on_callback(
            bot, chat_id=chat_id, code=code, arg=arg,
            user_id=user.id, message=cb.message,
            user_lang=_user_lang(user),
        )
    except Exception:
        logger.exception("senseimafia: callback failed data=%s", cb.data)
        await cb.answer(t(_lang_for(service, chat_id, user),
                          "error_generic"), show_alert=True)
        return
    if reply:
        await cb.answer(_alert_text(reply)[:190])
    else:
        await cb.answer()


__all__ = ["router"]
