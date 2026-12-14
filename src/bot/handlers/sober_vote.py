"""«Сенсей вытрезвитель»: голосование в чате по reply или @username.

Формы вызова (без слэша, как другие триггеры «сенсей …»):
- ответом на сообщение игрока: «сенсей вытрезвитель»;
- с указанием ника: «сенсей вытрезвитель @username».

Кнопки голосования редактируют сообщение-уведомление; премиум-эмодзи
🗳 в уведомлениях выбирается случайно из набора VOTE_EMOJI_IDS.
"""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from src.core.container import Container
from src.services.sober_vote_service import (
    SOBER_CALLBACK_PREFIX,
    SOBER_PATTERN,
    SoberVoteService,
    announcement_text,
    progress_text,
    result_text,
    vote_keyboard,
)

logger = logging.getLogger(__name__)

router = Router(name="sober_vote")

_SIDE_BY_DATA = {"y": "for", "n": "against"}


async def _answer(callback: CallbackQuery, text: str, alert: bool = False) -> None:
    try:
        await callback.answer(text, show_alert=alert)
    except TelegramBadRequest:
        # Просроченное подтверждение не должно ломать голосование.
        pass


@router.message(F.text.regexp(SOBER_PATTERN))
async def trigger_sober_vote(message: Message, container: Container):
    """Запуск голосования: reply на сообщение или @username."""
    if not message.text:
        return
    match = SOBER_PATTERN.match(message.text.strip())
    username = match.group(1) if match else None
    if message.chat.type not in ("group", "supergroup"):
        await message.answer(
            "Голосование «вытрезвитель» работает только в группах.",
            parse_mode=None)
        return

    reply = message.reply_to_message
    target_id = None
    target_name = None
    if reply and reply.from_user and not reply.sender_chat:
        if reply.from_user.is_bot:
            await message.answer(
                "Бота нельзя отправлять на голосование.", parse_mode=None)
            return
        target_id = reply.from_user.id
        target_name = reply.from_user.full_name
    elif not username:
        await message.answer(
            "Ответь на сообщение игрока или напиши "
            "«сенсей вытрезвитель @username».", parse_mode=None)
        return

    service = SoberVoteService(container)
    outcome = await service.start(
        message.chat.id, message.from_user.id,
        target_id=target_id, target_name=target_name, username=username)
    if not outcome.get("ok"):
        await message.answer(outcome["error"], parse_mode=None)
        return

    sent = await message.answer(
        announcement_text(outcome["target_name"]),
        parse_mode="HTML", reply_markup=vote_keyboard())
    service.attach_message(message.chat.id, sent.message_id)


@router.callback_query(F.data.startswith(SOBER_CALLBACK_PREFIX))
async def cb_sober_vote(callback: CallbackQuery, container: Container):
    """Голос «за»/«против» в сообщении-уведомлении."""
    if not callback.message:
        await _answer(callback, "")
        return
    side = _SIDE_BY_DATA.get(callback.data.split(":", 1)[1])
    if side is None:
        await _answer(callback, "")
        return

    service = SoberVoteService(container)
    outcome = await service.cast(
        callback.message.chat.id, callback.from_user.id, side)
    if not outcome.get("ok"):
        # Цель и повторный голос — с предупреждением; устаревшее — без.
        await _answer(callback, outcome["error"],
                      alert=outcome.get("code") in ("target", "voted"))
        return

    counts = outcome["counts"]
    if outcome.get("resolved"):
        text = result_text(outcome["resolved"], outcome["target_name"])
    else:
        text = progress_text(outcome["target_name"], counts)
    try:
        await callback.message.edit_text(text, parse_mode="HTML")
    except TelegramBadRequest:
        # Сообщение удалено — голосование уже зафиксировано в сервисе.
        logger.debug("Sober vote message edit failed chat=%s",
                     callback.message.chat.id)
    await _answer(
        callback,
        "Голосование завершено" if outcome.get("resolved")
        else f"Принято: {counts['for']}/5 за · {counts['against']}/5 против")
