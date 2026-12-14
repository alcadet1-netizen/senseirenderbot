"""«Сенсей вытрезвитель»: голосование реакциями в чате.

Формы вызова (без слэша, как другие триггеры «сенсей …»):
- ответом на сообщение игрока: «сенсей вытрезвитель»;
- с указанием ника: «сенсей вытрезвитель @username».

Одно сообщение-уведомление со смешной фразой, счётчиком и понятным
таймером («Конец голосования через ~N мин»): голосуем реакциями на
него — 👍 за, 👎 против. Бот считает реакции и редактирует счёт; при
5 голосах одной стороны завершает голосование, по истечении TTL первая
реакция закрывает окно с пометкой «время вышло». Премиум-эмодзи
🗳 выбирается случайно из набора VOTE_EMOJI_IDS.

Фильтр `ActiveSoberVoteFilter` пропускает ровно реакции на активное
окно голосования — остальные (включая капчу) идут своим хендлерам.
"""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message, MessageReactionUpdated

from src.core.container import Container
from src.services.sober_vote_service import (
    SOBER_CALLBACK_PREFIX,
    SOBER_PATTERN,
    SoberVoteService,
    announcement_text,
    expired_text,
    peek_vote,
    progress_text,
    result_text,
)

logger = logging.getLogger(__name__)

router = Router(name="sober_vote")


class ActiveSoberVoteFilter(BaseFilter):
    """Только реакции на сообщение активного голосования в этом чате."""

    async def __call__(self, event: MessageReactionUpdated) -> bool:
        # Peek без снятия: просроченное окно обрабатывает сам хендлер
        # (показывает «время вышло»), а не уходит мимо в капчу.
        vote = peek_vote(event.chat.id)
        return bool(vote and vote.get("message_id") == event.message_id)


async def _answer(callback: CallbackQuery, text: str, alert: bool = False) -> None:
    try:
        await callback.answer(text, show_alert=alert)
    except TelegramBadRequest:
        # Просроченное подтверждение не должно ломать обработку.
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
        announcement_text(outcome["target_name"], outcome["phrase"],
                          outcome["created"]),
        parse_mode="HTML")
    service.attach_message(message.chat.id, sent.message_id)


@router.message_reaction(ActiveSoberVoteFilter())
async def on_sober_reaction(event: MessageReactionUpdated, container: Container):
    """Считает реакции 👍/👎 на окно голосования и редактирует счёт."""
    service = SoberVoteService(container)
    outcome = await service.apply_reaction(
        event.chat.id, event.message_id,
        user=event.user, reactions=event.new_reaction)
    if outcome.get("code") == "expired":
        text = expired_text(outcome["target_name"], outcome["counts"],
                            outcome["phrase"])
    elif not outcome.get("ok") or not outcome.get("changed"):
        return
    else:
        counts = outcome["counts"]
        if outcome.get("resolved"):
            text = result_text(outcome["resolved"], outcome["target_name"],
                               counts, outcome["phrase"])
        else:
            text = progress_text(outcome["target_name"], counts,
                                 outcome["phrase"], outcome["created"])
    try:
        await event.bot.edit_message_text(
            chat_id=event.chat.id, message_id=event.message_id,
            text=text, parse_mode="HTML")
    except TelegramBadRequest:
        # Сообщение удалено — голосование уже зафиксировано в сервисе.
        logger.debug("Sober vote reaction edit failed chat=%s",
                     event.chat.id)


@router.callback_query(F.data.startswith(SOBER_CALLBACK_PREFIX))
async def cb_sober_vote_legacy(callback: CallbackQuery):
    """Кнопки старых окон голосования: подсказка, что голосуем реакциями."""
    await _answer(callback, "Голосуй реакциями на сообщение: "
                            "👍 — за, 👎 — против.", alert=True)
