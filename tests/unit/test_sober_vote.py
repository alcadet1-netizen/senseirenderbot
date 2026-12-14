"""Сенсей вытрезвитель: голосование реакциями, вытрезвитель, кулдаун."""
import re
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from src.bot.handlers.sober_vote import (
    ActiveSoberVoteFilter,
    cb_sober_vote_legacy,
    on_sober_reaction,
    trigger_sober_vote,
)
from src.core.constants import VOTE_EMOJI_IDS
from src.core.visuals import Visuals
from src.services import sober_vote_service as sv
from src.services.sober_vote_service import (
    COOLDOWN_FIELD,
    FUNNY_PHRASES,
    SOBER_PATTERN,
    SoberVoteService,
    announcement_text,
    expired_text,
    progress_text,
    result_text,
    timer_text,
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


def make_container(docs=(), muted=False):
    _, moderation, users = make_service(docs, muted)
    container = NS(
        mongo_client=NS(database=NS(users=users)),
        moderation_service=moderation)
    return container, moderation, users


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


def reaction_event(user_id, emoji="👍", chat_id=-100500, message_id=77,
                   bot=None):
    return NS(
        chat=NS(id=chat_id),
        message_id=message_id,
        user=(NS(id=user_id, is_bot=False) if user_id is not None else None),
        new_reaction=([NS(emoji=emoji)] if emoji else []),
        bot=bot or NS(edit_message_text=AsyncMock()),
    )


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
async def test_trigger_opens_single_reaction_window_with_funny_phrase():
    message = group_msg(reply=reply_to(NS(
        id=7, is_bot=False, full_name="Цель", username="target")))
    container, _, _ = make_container()
    await trigger_sober_vote(message, container)

    vote = sv._ACTIVE.get(message.chat.id)
    assert vote and vote["target_id"] == 7 and vote["message_id"] == 77
    assert vote["phrase"] in FUNNY_PHRASES

    sent = message.answer.await_args
    assert message.answer.await_count == 1  # одно окно
    assert sent.kwargs["parse_mode"] == "HTML"
    assert "reply_markup" not in sent.kwargs  # голосуем реакциями, не кнопками
    text = sent.args[0]
    assert f"{vote['phrase']}: Цель" in text
    assert "Голосуй реакциями" in text and "👍 — за" in text and "👎 — против" in text
    assert "За — 0/5" in text and "Цель не голосует" in text
    assert "Конец голосования через ~" in text  # понятный таймер в окне
    assert TG_EMOJI_RE.search(text)


@pytest.mark.asyncio
async def test_trigger_resolves_username_and_rejects_duplicates():
    docs = [{"id": 7, "username": "Target", "first_name": "Цель"},
            {"id": 8, "username": "Other", "first_name": "Другой"}]
    service, _, _ = make_service(docs)
    outcome = await service.start(-100500, 1, username="target")
    assert outcome["ok"] and outcome["target_id"] == 7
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


# ——— Реакции: подсчёт и решения —————————————————————————————

@pytest.mark.asyncio
async def test_five_likes_send_target_to_sober_for_five_hours():
    container, moderation, _ = make_container()
    await trigger_sober_vote(
        group_msg(reply=reply_to(NS(
            id=7, is_bot=False, full_name="Цель"))), container)

    bot = NS(edit_message_text=AsyncMock())
    for voter in (10, 11, 12, 13, 14):
        event = reaction_event(voter, "👍", bot=bot)
        await on_sober_reaction(event, container)

    # Четыре прогресс-редактирования и одно итоговое — то же окно.
    assert bot.edit_message_text.await_count == 5
    final = bot.edit_message_text.await_args.kwargs["text"]
    assert "вытрезвителе на 5 часов" in final
    assert "За — 5/5" in final
    assert TG_EMOJI_RE.search(final)
    assert -100500 not in sv._ACTIVE
    moderation.mute_user.assert_awaited_once()
    until = moderation.mute_user.await_args.kwargs["until"]
    assert abs(until - datetime.now(UTC)
               - timedelta(hours=5)).total_seconds() < 10


@pytest.mark.asyncio
async def test_five_dislikes_set_one_hour_cooldown():
    container, moderation, users = make_container([{"id": 7}])
    await trigger_sober_vote(
        group_msg(reply=reply_to(NS(
            id=7, is_bot=False, full_name="Цель"))), container)

    bot = NS(edit_message_text=AsyncMock())
    for voter in (10, 11, 12, 13, 14):
        await on_sober_reaction(reaction_event(voter, "👎", bot=bot), container)

    final = bot.edit_message_text.await_args.kwargs["text"]
    assert "не прошло" in final and "Против — 5/5" in final
    moderation.mute_user.assert_not_awaited()
    stored = users.docs[7][COOLDOWN_FIELD]
    assert isinstance(stored, datetime)
    assert abs(stored - datetime.now(UTC)
               - timedelta(hours=1)).total_seconds() < 10
    # Перерыв: новое голосование против него не открывается.
    outcome = await SoberVoteService(container).start(
        -100500, 1, target_id=7, target_name="Цель")
    assert not outcome["ok"] and "Перерыв" in outcome["error"]


@pytest.mark.asyncio
async def test_switching_and_removing_reactions_moves_the_vote():
    container, _, _ = make_container()
    await trigger_sober_vote(
        group_msg(reply=reply_to(NS(
            id=7, is_bot=False, full_name="Цель"))), container)
    service = SoberVoteService(container)
    vote = sv._ACTIVE[-100500]

    await service.apply_reaction(-100500, 77, user=NS(id=10, is_bot=False),
                                 reactions=[NS(emoji="👍")])
    await service.apply_reaction(-100500, 77, user=NS(id=11, is_bot=False),
                                 reactions=[NS(emoji="👍")])
    assert len(vote["votes_for"]) == 2 and not vote["votes_against"]

    # 10 переключается на 👎: голос переносится.
    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=10, is_bot=False),
        reactions=[NS(emoji="👎")])
    assert outcome["counts"] == {"for": 1, "against": 1}

    # 11 снимает реакцию: голос исчезает.
    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=11, is_bot=False), reactions=[])
    assert outcome["counts"] == {"for": 0, "against": 1}
    assert outcome["changed"] is True


@pytest.mark.asyncio
async def test_target_odd_and_anonymous_reactions_are_ignored():
    container, _, _ = make_container()
    await trigger_sober_vote(
        group_msg(reply=reply_to(NS(
            id=7, is_bot=False, full_name="Цель"))), container)
    service = SoberVoteService(container)
    vote = sv._ACTIVE[-100500]

    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=7, is_bot=False), reactions=[NS(emoji="👍")])
    assert not outcome["ok"] and outcome["code"] == "target"
    outcome = await service.apply_reaction(
        -100500, 77, user=None, reactions=[NS(emoji="👍")])
    assert not outcome["ok"] and outcome["code"] == "ignored"
    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=12, is_bot=True), reactions=[NS(emoji="👍")])
    assert not outcome["ok"] and outcome["code"] == "ignored"
    # Чужая реакция не меняет состав и не требует редактирования.
    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=13, is_bot=False), reactions=[NS(emoji="❤")])
    assert outcome["ok"] and outcome["changed"] is False
    assert not vote["votes_for"] and not vote["votes_against"]


@pytest.mark.asyncio
async def test_stale_and_expired_votes_are_ignored():
    container, _, _ = make_container()
    service = SoberVoteService(container)
    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=10, is_bot=False), reactions=[NS(emoji="👍")])
    assert not outcome["ok"] and outcome["code"] == "stale"

    await service.start(-100500, 1, target_id=7, target_name="Цель")
    service.attach_message(-100500, 77)
    sv._ACTIVE[-100500]["created"] = time.time() - sv.VOTE_TTL_SECONDS - 1
    outcome = await service.apply_reaction(
        -100500, 77, user=NS(id=10, is_bot=False), reactions=[NS(emoji="👍")])
    # Просроченное окно закрывается с пометкой «время вышло» (снимается).
    assert not outcome["ok"] and outcome["code"] == "expired"
    assert outcome["counts"] == {"for": 0, "against": 0}
    assert -100500 not in sv._ACTIVE
    # Просроченное голосование не блокирует новое.
    outcome = await service.start(-100500, 1, target_id=8, target_name="Друг")
    assert outcome["ok"]


# ——— Фильтр: чужие реакции уходят своим хендлерам (капче) —————

@pytest.mark.asyncio
async def test_filter_matches_only_the_active_window():
    filt = ActiveSoberVoteFilter()
    # Голосований нет — фильтр пропускает апдейт дальше (капча).
    assert not await filt(reaction_event(10, "👍", message_id=1))

    container, _, _ = make_container()
    await trigger_sober_vote(
        group_msg(reply=reply_to(NS(
            id=7, is_bot=False, full_name="Цель"))), container)
    assert await filt(reaction_event(10, "👍", message_id=77))
    assert not await filt(reaction_event(10, "👍", message_id=1))  # сообщение капчи
    assert not await filt(reaction_event(10, "👍", chat_id=-777, message_id=77))

    # После завершения фильтр снова пропускает — окно снято.
    for voter in (10, 11, 12, 13, 14):
        await SoberVoteService(container).apply_reaction(
            -100500, 77, user=NS(id=voter, is_bot=False),
            reactions=[NS(emoji="👎")])
    assert not await filt(reaction_event(15, "👍", message_id=77))


# ——— Одно окно, без спама ————————————————————————————————————

@pytest.mark.asyncio
async def test_second_command_keeps_single_window_without_extra_messages():
    container, _, _ = make_container()
    first = group_msg(reply=reply_to(NS(
        id=7, is_bot=False, full_name="Цель", username="target")))
    await trigger_sober_vote(first, container)
    assert first.answer.await_count == 1
    window = sv._ACTIVE[first.chat.id]
    assert window["message_id"] == 77

    second = group_msg(text="сенсей вытрезвитель @other")
    await trigger_sober_vote(second, container)
    assert second.answer.await_count == 1
    assert "уже идёт" in second.answer.await_args.args[0]
    assert sv._ACTIVE[first.chat.id] is window
    assert window["message_id"] == 77
    assert first.answer.await_count == 1


# ——— Legacy-кнопки старых окон ———————————————————————————————

@pytest.mark.asyncio
async def test_legacy_button_callback_points_to_reactions():
    callback = NS(data="sober:y", answer=AsyncMock())
    await cb_sober_vote_legacy(callback)
    assert "реакциями" in callback.answer.await_args.args[0]
    assert callback.answer.await_args.kwargs.get("show_alert") is True


# ——— Премиум-эмодзи и тексты —————————————————————————————————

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
    phrase = FUNNY_PHRASES[0]
    created = time.time()
    for text in (announcement_text("<b>Цель</b>", phrase, created),
                 progress_text("<b>Цель</b>", {"for": 2, "against": 1},
                               phrase, created),
                 result_text("for", "<b>Цель</b>",
                             {"for": 5, "against": 1}, phrase),
                 result_text("against", "<b>Цель</b>",
                             {"for": 1, "against": 5}, phrase),
                 expired_text("<b>Цель</b>", {"for": 3, "against": 1},
                              phrase)):
        assert "&lt;b&gt;" in text
        assert "<b>Цель</b>" not in text
        assert TG_EMOJI_RE.search(text)
    assert phrase in announcement_text("Цель", phrase, created)
    assert "Голосуй реакциями" in announcement_text("Цель", phrase, created)
    assert "Конец голосования через" in announcement_text(
        "Цель", phrase, created)
    assert "Конец голосования через" in progress_text(
        "Цель", {"for": 2, "against": 1}, phrase, created)
    assert "Время вышло" in expired_text(
        "Цель", {"for": 3, "against": 1}, phrase)
    assert "5/5" in result_text("against", "Цель",
                                {"for": 1, "against": 5}, phrase)
    assert "на 5 часов" in result_text("for", "Цель",
                                       {"for": 5, "against": 0}, phrase)


# ——— Таймер конца голосования ——————————————————————————————

def test_timer_text_counts_down_clearly():
    # Полные 30 минут в момент старта.
    assert timer_text(1000.0, now=1000.0) == \
        "⏳ Конец голосования через ~30 мин"
    # Округление вверх: 61 секунда → «~2 мин».
    assert timer_text(1000.0, now=1000.0 + 1739) == \
        "⏳ Конец голосования через ~2 мин"
    # Последняя минута — без дробей.
    assert timer_text(1000.0, now=1000.0 + 1770) == \
        "⏳ Конец голосования через меньше минуты"
    # После TTL — «время вышло».
    assert timer_text(1000.0, now=1000.0 + 1801) == "⏳ Время вышло"


@pytest.mark.asyncio
async def test_expired_window_closes_visibly_on_first_reaction():
    container, moderation, users = make_container([{"id": 7}])
    await trigger_sober_vote(
        group_msg(reply=reply_to(NS(
            id=7, is_bot=False, full_name="Цель"))), container)
    sv._ACTIVE[-100500]["created"] = time.time() - sv.VOTE_TTL_SECONDS - 1

    bot = NS(edit_message_text=AsyncMock())
    await on_sober_reaction(reaction_event(10, "👍", bot=bot), container)

    # Одна правка «время вышло», без мута и кулдауна, окно снято.
    assert bot.edit_message_text.await_count == 1
    text = bot.edit_message_text.await_args.kwargs["text"]
    assert "Время вышло — голосование закрыто" in text
    assert "За — 0/5" in text
    moderation.mute_user.assert_not_awaited()
    assert COOLDOWN_FIELD not in users.docs.get(7, {})
    assert -100500 not in sv._ACTIVE
    # Дальше реакция на это сообщение уходит мимо (в капчу) — фильтр молчит.
    filt = ActiveSoberVoteFilter()
    assert not await filt(reaction_event(11, "👍", message_id=77))


def test_funny_phrase_pool_is_unique_and_ru():
    assert len(FUNNY_PHRASES) >= 8
    assert len(set(FUNNY_PHRASES)) == len(FUNNY_PHRASES)
    assert "этому телу пора спать" in FUNNY_PHRASES
