"""Капча на входе: кнопка проверки и обновления реакций.

Два входа:
* ``callback_data="captcha:check:<nonce>"`` — игрок нажал «Я поставил»;
* ``MessageReactionUpdated`` — Telegram сам сообщил о реакции.

Как это работает вместе:

* Telegram присылает ``message_reaction`` — записываем увиденную реакцию в
  состояние и, если она правильная, открываем доступ сразу.
* Игрок нажимает «Я поставил» — сравниваем сохранённое с ожидаемым.
* Ничего не пришло — честно просим поставить реакцию и нажать ещё раз.

Проверить реакции сообщения запросом нельзя: в Bot API такого метода нет.
Поэтому единственный источник правды — само обновление от Telegram. Кнопка
существует на случай, когда обновление задержалось или не дошло: она
перечитывает состояние и повторяет сравнение.
"""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message, MessageReactionUpdated

from src.bot.presenters.captcha_presenter import CaptchaPresenter
from src.core.container import Container
from src.services.captcha_service import normalize_reaction

logger = logging.getLogger(__name__)

router = Router(name="captcha")


async def _grant_access(bot, chat_id: int, message_id: int | None, user_name: str = "сенсей", container=None, user_id: int | None = None) -> None:
    """Сообщает об успехе и убирает кнопку, чтобы её нельзя было нажать снова."""
    try:
        await bot.edit_message_text(
            text=CaptchaPresenter.render_success(),
            chat_id=chat_id,
            message_id=message_id,
            parse_mode="HTML",
            reply_markup=None,
        )
    except Exception as exc:
        logger.debug("Unable to edit captcha message after success: %s", exc)

    # Доступ открыт — сразу показываем обычное приветствие, чтобы игрок не
    # остался с пустым экраном после проверки.
    await _send_menu(bot, chat_id, user_name)
    await _replay_pending_start(bot, chat_id, container)

    # Выбор языка уведомлений: один раз, сразу после капчи. best-effort —
    # сбой выбора языка не должен выглядеть как провал капчи.
    if container is not None and user_id:
        from src.bot.language_menu import offer_language_selection
        try:
            await offer_language_selection(bot, chat_id, container, user_id)
        except Exception:
            logger.debug('Language offer skipped after captcha', exc_info=True)


async def _replay_pending_start(bot, chat_id: int, container) -> None:
    """Отрабатывает диплинк, который пришёл до капчи.

    Игрок перешёл по ``/start ref_123`` и упёрся в капчу. Ссылку мы
    сохранили; теперь, когда доступ открыт, повторяем её обработку — иначе
    приглашение терялось бы навсегда.
    """
    service = getattr(container, "captcha_service", None)
    if service is None:
        return
    try:
        args = await service.pop_pending_start_args(chat_id)
    except Exception as exc:
        logger.debug("Unable to read pending start args: %s", exc)
        return
    if not args:
        return

    try:
        if args.startswith("ref_"):
            referral = getattr(container, "referral_service", None)
            if referral is not None:
                _, message = await referral.process_referral(chat_id, args)
                await bot.send_message(chat_id, message, parse_mode="HTML")
                logger.info("Pending referral applied for user %s", chat_id)
        elif args.startswith("check_"):
            # Чек активируется кнопкой в интерфейсе чека; здесь достаточно
            # вернуть игроку ссылку, чтобы он не искал её заново.
            await bot.send_message(
                chat_id,
                "🎟 Чек из ссылки ждёт активации: открой его в меню бота.",
            )
    except Exception as exc:
        logger.warning("Unable to replay pending start for %s: %s", chat_id, exc)


async def _send_menu(bot, chat_id: int, user_name: str) -> None:
    """Показывает обычное меню после (или повторно после) проверки."""
    try:
        from src.bot.keyboards.reply import get_main_keyboard
        from src.core.visuals import Visuals

        await bot.send_message(
            chat_id,
            Visuals.start_menu(user_name),
            parse_mode="HTML",
            reply_markup=get_main_keyboard(),
        )
    except Exception as exc:
        logger.debug("Unable to send post-captcha menu: %s", exc)


@router.callback_query(F.data.startswith("captcha:check:"))
async def cb_captcha_check(callback: CallbackQuery, container: Container) -> None:
    """Кнопка «Я поставил»: смотрим, видит ли бот нужную реакцию.

    Bot API не умеет запрашивать реакции сообщения, поэтому источник один —
    обновление ``message_reaction``, которое мы сохранили в состояние. Если
    реакции так и не дождались, честно просим поставить её ещё раз, а не
    пускаем вслепую.
    """
    user = callback.from_user
    service = getattr(container, "captcha_service", None)
    if service is None:
        await callback.answer("Проверка временно недоступна", show_alert=True)
        return

    nonce = (callback.data or "").split(":")[-1]
    state = await service.get_state(user.id)

    if state is None:
        # Подсказка обязательна: без неё игрок не знает, как начать заново.
        await callback.answer(
            "Проверка не найдена. Напиши /captcha — начнём заново.",
            show_alert=True,
        )
        return
    if state.get("nonce") and state.get("nonce") != nonce:
        # Кнопка от старой попытки: уже выдана новая. /captcha — единственный
        # способ показать её, поэтому говорим об этом прямо в алерте.
        await callback.answer(
            "Эта проверка устарела. Напиши /captcha — покажу новую.",
            show_alert=True,
        )
        return
    if state.get("status") == "passed":
        # Кнопка осталась в переписке. Молчать нельзя: игрок нажал и ждёт
        # хоть какой-то реакции, поэтому заново показываем меню.
        await callback.answer("Уже пройдено ✅")
        await _send_menu(callback.bot, callback.message.chat.id, user.first_name or "сенсей")
        return

    expected = state.get("reaction")
    seen = state.get("seen_reactions") or []
    seen_message = state.get("seen_message_id")
    same_message = seen_message is None or seen_message == state.get("message_id")

    # Сравнение — в нормализованной форме: Telegram присылает «❤» без
    # U+FE0F, а в пуле капчи «❤️» с ним. Побайтно такая реакция никогда
    # не засчитывалась, хотя игрок ставил именно её.
    expected_norm = normalize_reaction(expected or "")
    seen_norm = [normalize_reaction(item) for item in seen]

    if expected_norm and expected_norm in seen_norm and same_message:
        await service.mark_passed(user.id)
        await callback.answer("Проверка пройдена ✅")
        await _grant_access(
            callback.bot, callback.message.chat.id,
            state.get("message_id"), user.first_name or "сенсей", container,
            user_id=user.id,
        )
        return

    # Обновление от Telegram уже посчитало этот промах (оно видно в seen):
    # повторный подсчёт сжигал бы попытку зря и путал счётчик у игрока.
    already_counted = bool(seen) and same_message
    result = await service.verify(user.id, count_failure=not already_counted)
    reason = result.get("reason")

    if reason == "expired":
        await callback.answer("Время вышло", show_alert=True)
        await _replace_with_expired(callback, container)
        return
    if reason == "too_many":
        await callback.answer("Слишком много попыток", show_alert=True)
        await _replace_with_blocked(callback)
        return

    left = int(result.get("attempts_left") or 0)
    if left <= 0:
        # Пятый промах: сразу показываем выход, а не тупик «попыток: 0».
        await callback.answer("Слишком много попыток", show_alert=True)
        await _replace_with_blocked(callback)
        return
    # Диагностика для живого чата: видно, что ожидали и что реально
    # записало обновление (пустой seen = обновление не дошло).
    logger.debug(
        "Captcha button check failed: user=%s expected=%r seen=%r seen_message=%s captcha_message=%s",
        user.id, expected_norm, seen_norm, seen_message, state.get("message_id"),
    )
    # Алерт и рамка обязаны называть эмодзи: иначе игрок читает
    # «не вижу нужную реакцию» и не знает, что именно ставить.
    hint = f" — нужна {expected}" if expected else ""
    await callback.answer(f"Не вижу нужную реакцию{hint}", show_alert=True)
    try:
        await callback.bot.edit_message_text(
            text=CaptchaPresenter.render_wrong_reaction(left, expected or ""),
            chat_id=callback.message.chat.id,
            message_id=state.get("message_id") or callback.message.message_id,
            parse_mode="HTML",
            reply_markup=CaptchaPresenter.keyboard(expected, nonce),
        )
    except Exception as exc:
        logger.debug("Unable to update captcha message: %s", exc)




async def _replace_with_expired(callback: CallbackQuery, container: Container) -> None:
    try:
        await callback.bot.edit_message_text(
            text=CaptchaPresenter.render_expired(),
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            parse_mode="HTML",
            reply_markup=CaptchaPresenter.retry_keyboard(),
        )
    except Exception:
        pass


async def _replace_with_blocked(callback: CallbackQuery) -> None:
    try:
        await callback.bot.edit_message_text(
            text=CaptchaPresenter.render_too_many(),
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            parse_mode="HTML",
            reply_markup=CaptchaPresenter.retry_keyboard(),
        )
    except Exception:
        pass


@router.message(F.text.startswith("/captcha"))
async def cmd_captcha(message: Message, container: Container) -> None:
    """Показывает капчу по команде — например, если сообщение потерялось."""
    user = message.from_user
    service = getattr(container, "captcha_service", None)
    if service is None or user is None:
        return
    if message.chat.type != "private":
        await message.answer("Проверка работает только в личных сообщениях.")
        return
    if await service.is_passed(user.id):
        await message.answer("Проверка уже пройдена ✅")
        return

    state = await service.issue(user.id, keep_active=True)
    sent = await message.answer(
        CaptchaPresenter.render_request(state["reaction"], user.first_name or "друг"),
        parse_mode="HTML",
        reply_markup=CaptchaPresenter.keyboard(state["reaction"], state["nonce"]),
    )
    await service.attach_message(user.id, sent.message_id)


@router.callback_query(F.data == "captcha:restart")
async def cb_captcha_restart(callback: CallbackQuery, container: Container) -> None:
    """Новая попытка после истечения или после исчерпания промахов."""
    user = callback.from_user
    service = getattr(container, "captcha_service", None)
    if service is None:
        await callback.answer("Проверка временно недоступна", show_alert=True)
        return

    state = await service.issue(user.id)
    text = CaptchaPresenter.render_request(state["reaction"], user.first_name or "друг")
    try:
        await callback.bot.edit_message_text(
            text=text,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            parse_mode="HTML",
            reply_markup=CaptchaPresenter.keyboard(state["reaction"], state["nonce"]),
        )
        await service.attach_message(user.id, callback.message.message_id)
    except Exception as exc:
        logger.debug("Unable to restart captcha: %s", exc)
    await callback.answer("Новая проверка выдана")


async def _hint_after_reaction(event: MessageReactionUpdated, state: dict, result: dict) -> None:
    """Правит сообщение капчи, когда проверка по реакции не прошла.

    Без этого игрок, поставивший не тот эмодзи, видел тишину: попытка
    сгорала, а сообщение продолжало молчать о нужной реакции. Здесь любая
    неудача заканчивается явным ответом — с эмодзи, счётчиком попыток или
    кнопкой «начать заново».
    """
    reason = result.get("reason")
    expected = state.get("reaction") or result.get("expected") or ""
    target = state.get("message_id")

    if reason in ("expired", "too_many"):
        # Срок вышел или попытки кончились: показываем кнопку нового
        # старта, как это делает проверка по кнопке.
        if not target:
            return
        text = (
            CaptchaPresenter.render_expired()
            if reason == "expired"
            else CaptchaPresenter.render_too_many()
        )
        markup = CaptchaPresenter.retry_keyboard()
    elif reason in ("wrong_reaction", "not_checked") and expected:
        # Правим только сообщение капчи: реакция на чужое сообщение к
        # проверке не относится, и подсказка там была бы путаницей.
        if target is None or int(target) != int(event.message_id):
            return
        left = int(result.get("attempts_left") or 0)
        if left <= 0:
            # Последняя попытка потрачена: сразу кнопка нового старта.
            text = CaptchaPresenter.render_too_many()
            markup = CaptchaPresenter.retry_keyboard()
        else:
            text = CaptchaPresenter.render_wrong_reaction(left, expected)
            markup = CaptchaPresenter.keyboard(expected, state.get("nonce") or "")
    else:
        # Чужое сообщение или неизвестная причина — не трогаем.
        return

    try:
        await event.bot.edit_message_text(
            text=text,
            chat_id=event.chat.id,
            message_id=int(target),
            parse_mode="HTML",
            reply_markup=markup,
        )
    except Exception as exc:
        logger.debug("Unable to hint after reaction update: %s", exc)


@router.message_reaction()
async def on_reaction(event: MessageReactionUpdated, container: Container) -> None:
    """Обновление реакции: если она правильная, открываем доступ сразу.

    Работает там, где Telegram вообще доставляет ``message_reaction``.
    Если реакция не подошла — сообщение капчи правится прямо здесь, с
    названным эмодзи: молчание оставляло игрока без ответа. Основной путь —
    кнопка, и она никуда не делась.
    """
    service = getattr(container, "captcha_service", None)
    user = event.user
    if service is None or user is None or user.is_bot:
        return

    state = await service.get_state(user.id)
    if state is None or state.get("status") == "passed":
        return

    # Капча живёт в личке и ждёт реакцию только на своё сообщение:
    # реакция на чужое сообщение (или в группе) затирала бы то, что бот
    # уже увидел на сообщении капчи, и ломала проверку кнопкой.
    if getattr(event.chat, "type", None) != "private":
        return
    captcha_message_id = state.get("message_id")
    if captcha_message_id is not None and int(captcha_message_id) != int(event.message_id):
        return

    # Запоминаем увиденное: кнопка потом прочитает именно это, потому что
    # Bot API не даёт запросить реакции сообщения напрямую.
    await service.record_reaction(user.id, event.message_id, event.new_reaction)
    logger.debug(
        "Captcha reaction update: user=%s message=%s new=%r expected=%r",
        user.id,
        event.message_id,
        [normalize_reaction(getattr(item, "emoji", None)) for item in event.new_reaction or ()],
        normalize_reaction(state.get("reaction") or ""),
    )

    result = await service.verify(
        user.id,
        new_reactions=event.new_reaction,
        message_id=event.message_id,
    )
    if result.get("ok"):
        logger.info("Captcha passed via reaction update: user=%s", user.id)
        await _grant_access(
            event.bot,
            event.chat.id,
            state.get("message_id") or event.message_id,
            user.first_name or "сенсей",
            container,
            user_id=user.id,
        )
        return

    # Не подошла: сразу говорим, какая реакция нужна (или показываем
    # кнопку нового старта), чтобы игрок не ждал ответа в тишине.
    await _hint_after_reaction(event, state, result)
