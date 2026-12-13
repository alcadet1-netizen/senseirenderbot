"""/doki · /доки — профиль пользователя из reply (админская команда)."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest

from src.bot.handlers.admin_commands import cmd_doki


def _msg(reply_user=None, text="/доки"):
    return NS(
        from_user=NS(id=42, username="admin", full_name="Admin"),
        reply_to_message=(NS(from_user=reply_user) if reply_user else None),
        text=text,
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_doki_without_reply_shows_hint():
    msg = _msg(reply_user=None)
    await cmd_doki(msg, NS())
    text = msg.answer.await_args.args[0]
    assert "Ответьте на сообщение" in text
    assert "/mysensei" in text


@pytest.mark.asyncio
async def test_doki_renders_target_profile_like_mysensei():
    target = NS(id=7, username="target", full_name="Target",
                first_name="Target", last_name=None, is_bot=False)
    msg = _msg(reply_user=target)
    container = NS()
    with patch("src.bot.handlers.user_commands.show_profile",
               new=AsyncMock()) as show:
        await cmd_doki(msg, container)
    show.assert_awaited_once_with(msg, container, target)
    msg.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_doki_refuses_bot_target():
    msg = _msg(reply_user=NS(id=99, is_bot=True, username="bot",
                             full_name="Bot"))
    await cmd_doki(msg, NS())
    text = msg.answer.await_args.args[0]
    assert "бот" in text.lower()
