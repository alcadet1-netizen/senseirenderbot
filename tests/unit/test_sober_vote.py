"""Сенсей вытрезвитель: голосование 5/5, вытрезвитель, кулдаун, премиум-эмодзи."""
import re
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from src.bot.handlers.sober_vote import cb_sober_vote, trigger_sober_vote
from src.core.constants import VOTE_EMOJI_IDS
from src.core.visuals import Visuals
from src.services import sober_vote_service as sv
from src.services.sober_vote_service import (
    COOLDOWN_FIELD,
    SOBER_PATTERN,
    SoberVoteService,
    announcement_text,
    progress_text,
    result_text,
)

TG_EMOJI_RE = re.compile(r'<tg-emoji emoji-id="(\d+)">([^<]+)</tg-emoji>')
APPROVED = {
    "5190524254172488949", "5974553796569731527", "5406804169950511501",
    "5379654045289956020", "5219765508215158926", "5253645013404894360",
}


@pytest.fixture(autouse=True)
def clean_vote_state():
    sv.reset_state()
    yield
    sv.reset_state()


class Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.rows:
            raise StopAsyncIteration
        return self.rows.pop(0)


class Users:
    """Минимальный фейк users-коллекции под запросы сервиса."""

    def __init__(self, docs=()):
        self.docs = {d["id"]: dict(d) for d in docs}

    def find(self, query, **kwargs):
        pattern = query.get("username")
        if pattern:
            rx = re.compile(pattern["$regex"], re.IGNORECASE)
            return Cursor([d for d in self.docs.values()
                           if rx.match(d.get("username") or "")])
        return Cursor(list(self.docs.values()))

    async def find_one(self, query, **kwargs):
        if "id" in query:
            doc = self.docs.get(query["id"])
            return dict(doc) if doc is not None else None
        rows = [d for d in self.docs.values()
                if all(d.get(k) == v for k, v in query.items())]
        return dict(rows[0]) if rows else None

    async def update_one(self, query, changes, **kwargs):
        doc = self.docs.get(query.get("id"))
        if doc is None:
            return NS(matched_count=0)
        doc.update(changes.get("$set", {}))
        for key, value in changes.get("$inc", {}).items():
            doc[key] = doc.get(key, 0) + value
        return NS(matched_count=1)


def make_service(docs=(), muted=False):
    moderation = NS(
        is_muted=AsyncMock(return_value=muted),
        mute_user=AsyncMock(return_value={"success": True}))
    users = Users(docs)
    container = NS(
        mongo_client=NS(database=NS(users=users)),
        moderation_service=moderation)
    return SoberVoteService(container), moderation, users


def group_msg(text="сенсей вытрезвитель", reply=None, chat_type="group"):
    return NS(
        text=text,
        chat=NS(id=-100500, type=chat_type),
        from_user=NS(id=1, is_bot=False, full_name="Инициатор"),
        reply_to_message=reply,
        answer=AsyncMock(return_value=NS(message_id=77)),
    )


def reply_to(user):
    return NS(from_user=user, sender_chat=None)


# ——— Триггер ————————————————————————————————————————————————

def test_pattern_accepts_both_forms_and_case():
    assert SOBER_PATTERN.match("сенсей вытрезвитель")
    assert SOBER_PATTERN.match("СЭНСЭЙ ВЫТРЕЗВИТЕЛЬ")
    assert SOBER_PATTERN.match("sensei вытрезвитель")
    match = SOBER_PATTERN.match("сенсей вытрезвитель @Ivan_99")
    assert match and match.group(1) == "Ivan_99"
    assert not SOBER_PATTERN.match("сенсей вытрезвитель сюда")
    assert not SOBER_PATTERN.match("просто вытрезвитель")


@pytest.mark.asyncio
async def test_trigger_private_chat_is_rejected():
    message = group_msg(chat_type="private")
    await trigger_sober_vote(message, NS())
    text = message.answer.await_args.args[0]
    assert "только в группах" in text


@pytest.mark.asyncio
async def test_trigger_without_target_shows_hint():
    message = group_msg(reply=None)
    await trigger_sober_vote(message, NS())
    text = message.answer.await_args.args[0]
    assert "@username" in text and "ответь" in text.lower()


@pytest.mark.asyncio
async def test_trigger_starts_vote_from_reply_with_premium_notice():
    message = group_msg(reply=reply_to(NS(
        id=7, is_bot=False, full_name="Цель", username="target")))
    await trigger_sober_vote(
        message,
        NS(mongo_client=NS(database=NS(users=Users())),
           moderation_service=NS(is_muted=AsyncMock(return_value=False),
                                 mute_user=AsyncMock())))
    vote = sv._ACTIVE.get(message.chat.id)
    assert vote and vote["target_id"] == 7 and vote["message_id"] == 77
    sent = message.answer.await_args
    assert sent.kwargs["parse_mode"] == "HTML"
    markup = sent.kwargs["reply_markup"]
    assert [b.callback_data for b in markup.inline_keyboard[0]] == [
        "sober:y", "sober:n"]
    assert TG_EMOJI_RE.search(sent.args[0])
    assert "0/5" in sent.args[0]


@pytest.mark.asyncio
async def test_trigger_resolves_username_and_rejects_duplicates():
    docs = [{"id": 7, "username": "Target", "first_name": "Цель"},
            {"id": 8, "username": "Other", "first_name": "Другой"}]
    service, _, _ = make_service(docs)
    outcome = await service.start(-100500, 1, username="target")
    assert outcome["ok"] and outcome["target_id"] == 7
    # В чате уже идёт голосование.
    outcome = await service.start(-100500, 1, username="other")
    assert not outcome["ok"] and "уже идёт" in outcome["error"]


@pytest.mark.asyncio
async def test_start_guards_self_muted_and_missing_user():
    service, moderation, _ = make_service([{"id": 1, "username": "init"}])
    outcome = await service.start(-1, 1, target_id=1, target_name="Я")
    assert not outcome["ok"] and "Себя" in outcome["error"]

    moderation.is_muted.return_value = True
    outcome = await service.start(-1, 1, target_id=7, target_name="Цель")
    assert not outcome["ok"] and "вытрезвителе" in outcome["error"]

    moderation.is_muted.return_value = False
    outcome = await service.start(-1, 1, username="ghost")
    assert not outcome["ok"] and "не найден" in outcome["error"]


# ——— Голосование ————————————————————————————————————————————

@pytest.mark.asyncio
async def test_five_for_sends_target_to_sober_for_five_hours():
    service, moderation, _ = make_service()
    await service.start(-100500, 1, target_id=7, target_name="Цель")
    result = None
    for voter in (10, 11, 12, 13, 14):
        result = await service.cast(-100500, voter, "for")
    assert result["resolved"] == "for"
    assert result["counts"] == {"for": 5, "against": 0}
    # Голосование снято, кулдаун не ставился.
    assert -100500 not in sv._ACTIVE
    moderation.mute_user.assert_awaited_once()
    args = moderation.mute_user.await_args
    assert args.args[0] == 7
    until = kwargs_until(args)
    assert abs(until - datetime.now(UTC)
               - timedelta(hours=5)).total_seconds() < 10


def kwargs_until(args):
    return args.kwargs["until"]


@pytest.mark.asyncio
async def test_five_against_sets_one_hour_cooldown():
    service, _, users = make_service([{"id": 7, "username": "target"}])
    await service.start(-100500, 1, target_id=7, target_name="Цель")
    result = None
    for voter in (10, 11, 12, 13, 14):
        result = await service.cast(-100500, voter, "against")
    assert result["resolved"] == "against"
    assert -100500 not in sv._ACTIVE

    stored = users.docs[7][COOLDOWN_FIELD]
    assert isinstance(stored, datetime)
    assert abs(stored - datetime.now(UTC)
               - timedelta(hours=1)).total_seconds() < 10
    # Новое голосование против того же игрока — перерыв.
    outcome = await service.start(-100500, 1, target_id=7, target_name="Цель")
    assert not outcome["ok"] and "Перерыв" in outcome["error"]


@pytest.mark.asyncio
async def test_target_cannot_vote_and_each_user_votes_once():
    service, _, _ = make_service()
    await service.start(-100500, 1, target_id=7, target_name="Цель")
    outcome = await service.cast(-100500, 7, "for")
    assert not outcome["ok"] and outcome["code"] == "target"
    outcome = await service.cast(-100500, 10, "for")
    assert outcome["ok"]
    outcome = await service.cast(-100500, 10, "against")
    assert not outcome["ok"] and outcome["code"] == "voted"


@pytest.mark.asyncio
async def test_stale_and_expired_votes_are_rejected():
    service, _, _ = make_service()
    outcome = await service.cast(-100500, 10, "for")
    assert not outcome["ok"] and outcome["code"] == "stale"

    await service.start(-100500, 1, target_id=7, target_name="Цель")
    sv._ACTIVE[-100500]["created"] = time.time() - sv.VOTE_TTL_SECONDS - 1
    outcome = await service.cast(-100500, 10, "for")
    assert not outcome["ok"] and outcome["code"] == "stale"
    # Просроченное голосование не блокирует новое.
    outcome = await service.start(-100500, 1, target_id=8, target_name="Друг")
    assert outcome["ok"]


# ——— Callback ———————————————————————————————————————————————

@pytest.mark.asyncio
async def test_callback_counts_progress_and_completes_vote():
    service, moderation, _ = make_service()
    await service.start(-100500, 1, target_id=7, target_name="Цель")

    def callback(voter, data="sober:y"):
        return NS(
            data=data,
            from_user=NS(id=voter),
            message=NS(chat=NS(id=-100500), edit_text=AsyncMock()),
            answer=AsyncMock())

    container = NS(
        mongo_client=NS(database=NS(users=Users())),
        moderation_service=moderation)

    first = callback(10)
    await cb_sober_vote(first, container)
    assert "Принято: 1/5" in first.answer.await_args.args[0]
    assert TG_EMOJI_RE.search(first.message.edit_text.await_args.args[0])

    for voter in (11, 12, 13):
        await cb_sober_vote(callback(voter), container)
    last = callback(14)
    await cb_sober_vote(last, container)
    text = last.message.edit_text.await_args.args[0]
    assert "вытрезвителе на 5 часов" in text
    assert TG_EMOJI_RE.search(text)
    assert "Голосование завершено" in last.answer.await_args.args[0]
    moderation.mute_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_callback_alerts_target_and_double_vote():
    service, _, _ = make_service()
    await service.start(-100500, 1, target_id=7, target_name="Цель")
    container = NS(
        mongo_client=NS(database=NS(users=Users())),
        moderation_service=NS(is_muted=AsyncMock(return_value=False),
                              mute_user=AsyncMock(return_value={"success": True})))

    def callback(voter):
        return NS(data="sober:y", from_user=NS(id=voter),
                  message=NS(chat=NS(id=-100500), edit_text=AsyncMock()),
                  answer=AsyncMock())

    target_cb = callback(7)
    await cb_sober_vote(target_cb, container)
    assert target_cb.answer.await_args.kwargs.get("show_alert") is True
    assert "голосовать не можешь" in target_cb.answer.await_args.args[0]

    voter_cb = callback(10)
    await cb_sober_vote(voter_cb, container)
    await cb_sober_vote(voter_cb, container)
    assert "уже голосовал" in voter_cb.answer.await_args.args[0]


# ——— Одно окно, без спама ————————————————————————————————————

@pytest.mark.asyncio
async def test_second_command_keeps_single_window_without_extra_messages():
    """Повторный вызов не создаёт второе окно и не шлёт лишних ответов."""
    container = NS(
        mongo_client=NS(database=NS(users=Users())),
        moderation_service=NS(is_muted=AsyncMock(return_value=False),
                              mute_user=AsyncMock(return_value={"success": True})))
    first = group_msg(reply=reply_to(NS(
        id=7, is_bot=False, full_name="Цель", username="target")))
    await trigger_sober_vote(first, container)
    assert first.answer.await_count == 1  # ровно одно окно-уведомление
    window = sv._ACTIVE[first.chat.id]
    assert window["message_id"] == 77

    # Вторая команда в тот же чат — один текст ошибки, окно прежнее.
    second = group_msg(text="сенсей вытрезвитель @other")
    await trigger_sober_vote(second, container)
    assert second.answer.await_count == 1
    assert "уже идёт" in second.answer.await_args.args[0]
    assert sv._ACTIVE[first.chat.id] is window
    assert window["message_id"] == 77
    # Первое окно не редактировалось и не дублировалось.
    assert first.answer.await_count == 1


@pytest.mark.asyncio
async def test_double_click_edits_the_same_window_only_once():
    """Двойной клик одного игрока: одно редактирование, второе — только alert."""
    service, moderation, _ = make_service()
    await service.start(-100500, 1, target_id=7, target_name="Цель")
    container = NS(
        mongo_client=NS(database=NS(users=Users())),
        moderation_service=moderation)

    def callback(voter):
        return NS(data="sober:y", from_user=NS(id=voter),
                  message=NS(chat=NS(id=-100500), edit_text=AsyncMock()),
                  answer=AsyncMock())

    click = callback(10)
    await cb_sober_vote(click, container)
    await cb_sober_vote(click, container)
    assert click.message.edit_text.await_count == 1  # то же самое окно
    assert click.answer.await_count == 2
    assert "Принято" in click.answer.await_args_list[0].args[0]
    assert "уже голосовал" in click.answer.await_args_list[1].args[0]


# ——— Премиум-эмодзи уведомлений ————————————————————————————

def test_vote_premium_emoji_ids_and_premiumize():
    assert len(VOTE_EMOJI_IDS) == 6
    assert len(set(VOTE_EMOJI_IDS)) == 6
    assert set(VOTE_EMOJI_IDS) == APPROVED
    assert Visuals._PREMIUMIZABLE["🗳"] == "random_vote_emoji"
    for _ in range(15):
        match = TG_EMOJI_RE.fullmatch(Visuals.random_vote_emoji())
        assert match and match.group(1) in APPROVED
        assert match.group(2) == "🗳"
        premium = TG_EMOJI_RE.search(Visuals.premiumize("🗳 уведомление"))
        assert premium and premium.group(1) in APPROVED


def test_notification_texts_are_html_safe_and_premiumized():
    for text in (announcement_text("<b>Цель</b>"),
                 progress_text("<b>Цель</b>", {"for": 2, "against": 1}),
                 result_text("for", "<b>Цель</b>"),
                 result_text("against", "<b>Цель</b>")):
        assert "&lt;b&gt;" in text
        assert "<b>Цель</b>" not in text
        assert TG_EMOJI_RE.search(text)
    assert "5/5" in result_text("against", "Цель")
    assert "на 5 часов" in result_text("for", "Цель")
