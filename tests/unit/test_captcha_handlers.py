"""Капча: кнопка «я поставил», обновление реакции и выдача доступа."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from aiogram.types import MessageReactionUpdated

from src.bot.handlers.captcha import cb_captcha_check, on_reaction
from src.services.captcha_service import (
    CAPTCHA_REACTIONS,
    MAX_ATTEMPTS,
    CaptchaService,
    normalize_reaction,
)

# «❤️» в пуле записано с U+FE0F, Telegram же присылает голый «❤» (U+2764).
HEART_DISPLAY = "\u2764\ufe0f"  # U+2764 U+FE0F
HEART_SERVER = "\u2764"          # U+2764 — форма, которую присылает Telegram

from tests.unit.test_captcha_service import FakeCollection


def build_service():
    return CaptchaService(NS(database=NS(captcha_states=FakeCollection())))


def make_callback(user_id=7, nonce="abc", message_id=555):
    bot = NS(
        edit_message_text=AsyncMock(),
        send_message=AsyncMock(),
    )
    callback = NS(
        from_user=NS(id=user_id, first_name="Player", is_bot=False),
        data=f"captcha:check:{nonce}",
        bot=bot,
        message=NS(chat=NS(id=user_id), message_id=message_id),
        answer=AsyncMock(),
    )
    return callback, bot


@pytest.mark.asyncio
async def test_button_passes_when_the_reaction_was_seen():
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    await service.record_reaction(7, 555, [{"emoji": state["reaction"]}])

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert await service.is_passed(7) is True
    assert callback.answer.await_args.args[0] == "Проверка пройдена ✅"
    # Доступ открыт — показали меню и убрали кнопку.
    assert bot.edit_message_text.await_count == 1
    assert bot.send_message.await_count == 1


@pytest.mark.asyncio
async def test_button_passes_when_telegram_sent_the_bare_heart():
    """Скриншот игрока: ❤️ поставлено, бот отвечает «не вижу».

    Пул ждёт «❤️» (U+2764 U+FE0F), обновление приносит «❤» (U+2764).
    Кнопка обязана засчитать реакцию в серверной форме.
    """
    service = build_service()
    state = await service.issue(7)
    service.collection.docs[7]["reaction"] = HEART_DISPLAY
    await service.attach_message(7, 555)
    await service.record_reaction(7, 555, [{"emoji": HEART_SERVER}])

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert await service.is_passed(7) is True
    assert callback.answer.await_args.args[0] == "Проверка пройдена ✅"
    assert bot.send_message.await_count == 1


@pytest.mark.asyncio
async def test_reaction_update_with_the_bare_heart_grants_access():
    """Та же серверная форма через путь обновления: доступ без кнопки."""
    service = build_service()
    state = await service.issue(7)
    service.collection.docs[7]["reaction"] = HEART_DISPLAY
    await service.attach_message(7, 555)

    bot = NS(edit_message_text=AsyncMock(), send_message=AsyncMock())
    event = MessageReactionUpdated.model_validate(dict(
        chat=dict(id=7, type="private"),
        message_id=555,
        date=1,
        old_reaction=[],
        new_reaction=[dict(type="emoji", emoji=HEART_SERVER)],
        user=dict(id=7, is_bot=False, first_name="Player"),
    ))
    event._bot = bot

    await on_reaction(event, NS(captcha_service=service))

    assert await service.is_passed(7) is True
    bot.edit_message_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_button_refuses_without_the_reaction():
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    # Реакция была, но чужая. Эмодзи нельзя брать из CAPTCHA_REACTIONS:
    # «👍» там есть, и тест проходил или падал в зависимости от того, что
    # выпало игроку — то есть проверял не то, что заявлено.
    foreign = "🤮"
    assert foreign not in CAPTCHA_REACTIONS
    await service.record_reaction(7, 555, [{"emoji": foreign}])

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    assert bot.send_message.await_count == 0, "доступа нет — меню не показываем"

    # Повторный ответ обязан называть эмодзи: без него игрок не знает,
    # что ставить. Проверяем и алерт, и отредактированную рамку, и кнопку.
    alert = callback.answer.await_args.args[0]
    assert "Не вижу нужную реакцию" in alert
    assert state["reaction"] in alert

    edited = bot.edit_message_text.await_args.kwargs["text"]
    assert state["reaction"] in edited

    markup = bot.edit_message_text.await_args.kwargs["reply_markup"]
    assert state["reaction"] in markup.inline_keyboard[0][0].text


@pytest.mark.asyncio
async def test_button_does_not_double_count_a_miss_counted_by_update():
    """Промах уже учтён обновлением — кнопка не сжигает попытку зря.

    Иначе одна ошибка стоила бы двух попыток, а счётчик в подсказке
    расходился бы с реальным числом.
    """
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    # Так выглядит промах, посчитанный on_reaction.
    await service.record_reaction(7, 555, [{"emoji": "🤮"}])
    await service.verify(7, new_reactions=[{"emoji": "🤮"}])
    assert (await service.get_state(7))["attempts"] == 1

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    assert (await service.get_state(7))["attempts"] == 1, "второй счёт запрещён"
    # Счётчик согласован с обновлением: 5 − 1 = 4.
    assert "Осталось попыток: 4" in bot.edit_message_text.await_args.kwargs["text"]


@pytest.mark.asyncio
async def test_last_miss_shows_the_blocked_frame_right_away():
    """Пятый промах сразу даёт рамку блокировки, а не «попыток: 0»."""
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    service.collection.docs[7]["attempts"] = MAX_ATTEMPTS - 1

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    edited = bot.edit_message_text.await_args.kwargs
    assert "СЛИШКОМ МНОГО ПОПЫТОК" in edited["text"]
    assert edited["reply_markup"].inline_keyboard[0][0].callback_data == "captcha:restart"


@pytest.mark.asyncio
async def test_reaction_on_a_different_message_does_not_pass():
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    await service.record_reaction(7, 999, [{"emoji": state["reaction"]}])

    callback, _ = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))
    assert await service.is_passed(7) is False


@pytest.mark.asyncio
async def test_stale_button_does_not_pass():
    """Кнопка от прошлой попытки не должна работать на новой."""
    service = build_service()
    state = await service.issue(7)
    await service.record_reaction(7, 555, [{"emoji": state["reaction"]}])

    callback, _ = make_callback(nonce="old-nonce")
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    assert "устарела" in callback.answer.await_args.args[0]
    # Без подсказки игрок не знал бы, как получить новую попытку.
    assert "/captcha" in callback.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_missing_state_alert_points_to_the_captcha_command():
    """Состояние пропало — алерт обязан говорить, что писать."""
    service = build_service()
    callback, _ = make_callback(nonce="any")
    await cb_captcha_check(callback, NS(captcha_service=service))

    alert = callback.answer.await_args.args[0]
    assert "Проверка не найдена" in alert
    assert "/captcha" in alert


@pytest.mark.asyncio
async def test_expired_captcha_tells_the_player_to_restart():
    service = build_service()
    state = await service.issue(7)
    service.collection.docs[7]["expires_at"] = 1

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert "Время вышло" in callback.answer.await_args.args[0]
    assert bot.edit_message_text.await_count == 1


@pytest.mark.asyncio
async def test_reaction_update_grants_access_immediately():
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)

    bot = NS(edit_message_text=AsyncMock(), send_message=AsyncMock())
    event = MessageReactionUpdated.model_validate(dict(
        chat=dict(id=7, type="private"),
        message_id=555,
        date=1,
        old_reaction=[dict(type="emoji", emoji="👍")],
        new_reaction=[dict(type="emoji", emoji=state["reaction"])],
        user=dict(id=7, is_bot=False, first_name="Player"),
    ))
    # bot у TelegramObject — read-only property над приватным полем,
    # поэтому подменяем именно поле.
    event._bot = bot

    await on_reaction(event, NS(captcha_service=service))

    assert await service.is_passed(7) is True
    bot.edit_message_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_wrong_reaction_update_does_not_grant_access():
    """Не та реакция в update: доступ не открыт, но ответ игроку дан.

    Раньше бот молчал — попытка сгорала без объяснения. Теперь сообщение
    капчи правится с явно названным эмодзи и счётчиком попыток.
    """
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)

    bot = NS(edit_message_text=AsyncMock(), send_message=AsyncMock())
    event = MessageReactionUpdated.model_validate(dict(
        chat=dict(id=7, type="private"),
        message_id=555,
        date=1,
        old_reaction=[],
        new_reaction=[dict(type="emoji", emoji="🤮")],
        user=dict(id=7, is_bot=False, first_name="Player"),
    ))
    # bot у TelegramObject — read-only property над приватным полем,
    # поэтому подменяем именно поле.
    event._bot = bot

    await on_reaction(event, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    bot.edit_message_text.assert_awaited_once()
    edited = bot.edit_message_text.await_args.kwargs
    assert state["reaction"] in edited["text"], "подсказка обязана называть эмодзи"
    assert edited["reply_markup"].inline_keyboard[0][0].text.endswith(state["reaction"])


@pytest.mark.asyncio
async def test_reaction_on_another_message_is_ignored():
    """Реакция на чужое сообщение не трогает капчу и не затирает увиденное."""
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    await service.record_reaction(7, 555, [{"emoji": state["reaction"]}])

    bot = NS(edit_message_text=AsyncMock(), send_message=AsyncMock())
    event = MessageReactionUpdated.model_validate(dict(
        chat=dict(id=7, type="private"),
        message_id=999,
        date=1,
        old_reaction=[],
        new_reaction=[dict(type="emoji", emoji="🤮")],
        user=dict(id=7, is_bot=False, first_name="Player"),
    ))
    event._bot = bot

    await on_reaction(event, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    bot.edit_message_text.assert_not_awaited()
    seen = (await service.get_state(7)).get("seen_reactions") or []
    assert state["reaction"] in seen, "уведённая реакция сообщения капчи не затёрта"


@pytest.mark.asyncio
async def test_expired_captcha_update_offers_a_fresh_attempt():
    """Протухшая капча при реакции показывает кнопку нового старта."""
    service = build_service()
    await service.issue(7)
    await service.attach_message(7, 555)
    service.collection.docs[7]["expires_at"] = 1

    bot = NS(edit_message_text=AsyncMock(), send_message=AsyncMock())
    event = MessageReactionUpdated.model_validate(dict(
        chat=dict(id=7, type="private"),
        message_id=555,
        date=1,
        old_reaction=[],
        new_reaction=[dict(type="emoji", emoji="👍")],
        user=dict(id=7, is_bot=False, first_name="Player"),
    ))
    event._bot = bot

    await on_reaction(event, NS(captcha_service=service))

    assert await service.is_passed(7) is False
    bot.edit_message_text.assert_awaited_once()
    edited = bot.edit_message_text.await_args.kwargs
    assert "ПРОВЕРКА ИСТЕКЛА" in edited["text"]
    assert edited["reply_markup"].inline_keyboard[0][0].callback_data == "captcha:restart"


# ---------------------------------------------------------------------------
# /start у нового игрока
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_shows_captcha_and_does_not_register_the_player():
    """Новый игрок при /start получает капчу, а профиль не создаётся."""
    from unittest.mock import patch

    from src.bot.handlers.user_commands import cmd_start

    service = build_service()
    container = NS(
        captcha_service=service,
        user_service=NS(get_or_create=AsyncMock()),
    )
    message = NS(
        from_user=NS(id=7, first_name="Player", username="player", last_name=None),
        chat=NS(id=7, type="private"),
        answer=AsyncMock(return_value=NS(message_id=42)),
        bot=NS(),
    )
    command = NS(args=None)

    await cmd_start(message, command, container)

    container.user_service.get_or_create.assert_not_awaited()
    message.answer.assert_awaited_once()
    assert "ПРОВЕРКА НА ЧЕЛОВЕКА" in message.answer.await_args.args[0]
    assert await service.is_passed(7) is False


@pytest.mark.asyncio
async def test_start_after_captcha_registers_the_player():
    """Прошедший капчу игрок при /start регистрируется как обычно."""
    from src.bot.handlers.user_commands import cmd_start

    service = build_service()
    await service.issue(7)
    await service.mark_passed(7)

    get_or_create = AsyncMock(return_value={"created": False, "user": {"coins": 0}})
    container = NS(
        captcha_service=service,
        user_service=NS(get_or_create=get_or_create),
    )
    message = NS(
        from_user=NS(id=7, first_name="Player", username="player", last_name=None),
        chat=NS(id=7, type="private"),
        answer=AsyncMock(return_value=NS(message_id=42)),
        bot=NS(),
    )

    await cmd_start(message, NS(args=None), container)

    get_or_create.assert_awaited_once()


@pytest.mark.asyncio
async def test_repeat_click_after_success_shows_the_menu_again():
    """Кнопка остаётся в переписке: повторное нажатие должно что-то вернуть."""
    service = build_service()
    state = await service.issue(7)
    await service.attach_message(7, 555)
    await service.mark_passed(7)

    callback, bot = make_callback(nonce=state["nonce"])
    await cb_captcha_check(callback, NS(captcha_service=service))

    assert callback.answer.await_args.args[0] == "Уже пройдено ✅"
    assert bot.send_message.await_count == 1, "меню должно появиться снова"


@pytest.mark.asyncio
async def test_captcha_command_repeats_the_active_challenge():
    """/captcha показывает ту же реакцию, что уже ждёт бот."""
    from src.bot.handlers.captcha import cmd_captcha

    service = build_service()
    state = await service.issue(7)

    message = NS(
        from_user=NS(id=7, first_name="Player"),
        chat=NS(id=7, type="private"),
        answer=AsyncMock(return_value=NS(message_id=77)),
    )
    await cmd_captcha(message, NS(captcha_service=service))

    text = message.answer.await_args.args[0]
    assert state["reaction"] in text
    assert (await service.get_state(7))["message_id"] == 77


@pytest.mark.asyncio
async def test_captcha_command_is_silent_for_verified_players():
    from src.bot.handlers.captcha import cmd_captcha

    service = build_service()
    await service.issue(7)
    await service.mark_passed(7)

    message = NS(
        from_user=NS(id=7, first_name="Player"),
        chat=NS(id=7, type="private"),
        answer=AsyncMock(),
    )
    await cmd_captcha(message, NS(captcha_service=service))

    assert message.answer.await_args.args[0] == "Проверка уже пройдена ✅"


@pytest.mark.asyncio
async def test_pending_referral_is_replayed_after_captcha():
    """Реферальная ссылка, съеденная капчей, отрабатывает после проверки."""
    from src.bot.handlers.captcha import _replay_pending_start

    service = build_service()
    await service.issue(7)
    await service.save_pending_start_args(7, "ref_12345")

    referral = NS(process_referral=AsyncMock(return_value=(True, "Ты приглашён!")))
    bot = NS(send_message=AsyncMock())
    await _replay_pending_start(bot, 7, NS(captcha_service=service, referral_service=referral))

    referral.process_referral.assert_awaited_once_with(7, "ref_12345")
    bot.send_message.assert_awaited_once()
    # Повторно не отыгрывается.
    await _replay_pending_start(bot, 7, NS(captcha_service=service, referral_service=referral))
    assert referral.process_referral.await_count == 1
