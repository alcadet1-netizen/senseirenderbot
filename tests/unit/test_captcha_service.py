"""Капча на входе: сервис, проверка реакции, срок жизни и лимит промахов."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from src.services.captcha_service import (
    CAPTCHA_TTL_SECONDS,
    MAX_ATTEMPTS,
    CaptchaService,
    normalize_reaction,
)

# Формы одного эмодзи: отображаемая (с селектором презентации) и серверная
# (без него). Telegram хранит реакции без U+FE0F, пул капчи «❤️» пишет с ним.
# Записаны escape-последовательностями, чтобы форма не зависела от редактора.
HEART_DISPLAY = "\u2764\ufe0f"  # U+2764 U+FE0F
HEART_SERVER = "\u2764"          # U+2764 — форма, которую присылает Telegram
BOLT_SERVER = "\u26a1"          # U+26A1
BOLT_DISPLAY = "\u26a1\ufe0f"  # U+26A1 U+FE0F


class FakeCollection:
    """Одна коллекция в памяти с нужным сервису набором операций."""

    def __init__(self):
        self.docs = {}

    async def find_one(self, query):
        doc = self.docs.get(query.get("user_id"))
        return dict(doc) if doc else None

    async def update_one(self, query, update, upsert=False):
        uid = query["user_id"]
        doc = self.docs.setdefault(uid, {"user_id": uid})
        for key, value in (update.get("$set") or {}).items():
            doc[key] = value
        for key, value in (update.get("$inc") or {}).items():
            doc[key] = doc.get(key, 0) + value
        # $unset есть в настоящем Mongo; без него фейк врал бы про удаление.
        for key in (update.get("$unset") or {}):
            doc.pop(key, None)
        return NS(matched_count=1, modified_count=1)

    async def find_one_and_update(self, query, update, upsert=False, return_document=None):
        uid = query["user_id"]
        doc = self.docs.setdefault(uid, {"user_id": uid})
        for key, value in (update.get("$inc") or {}).items():
            doc[key] = doc.get(key, 0) + value
        return dict(doc)

    async def delete_one(self, query):
        self.docs.pop(query.get("user_id"), None)
        return NS(deleted_count=1)

    def create_index(self, *args, **kwargs):
        return "ok"


def build_service():
    client = NS(database=NS(captcha_states=FakeCollection()))
    return CaptchaService(client)


@pytest.mark.asyncio
async def test_new_player_is_not_passed_and_gets_a_reaction():
    svc = build_service()
    assert await svc.is_passed(7) is False

    state = await svc.issue(7)
    assert state["reaction"] in __import__(
        "src.services.captcha_service", fromlist=["CAPTCHA_REACTIONS"]
    ).CAPTCHA_REACTIONS
    assert state["status"] == "pending"
    assert state["expires_at"] - state["created_at"] == CAPTCHA_TTL_SECONDS


@pytest.mark.asyncio
async def test_correct_reaction_passes_and_sticks():
    svc = build_service()
    state = await svc.issue(7)

    result = await svc.verify(7, new_reactions=[{"emoji": state["reaction"]}], message_id=None)

    assert result["ok"] is True
    assert await svc.is_passed(7) is True

    # Повторная проверка ничего не ломает и не считает промах.
    again = await svc.verify(7, new_reactions=[])
    assert again == {"ok": True, "reason": "already"}


@pytest.mark.asyncio
async def test_wrong_reaction_does_not_pass_and_counts_attempts():
    svc = build_service()
    state = await svc.issue(7)

    result = await svc.verify(7, new_reactions=[{"emoji": "🤮"}])
    assert result["ok"] is False
    assert result["reason"] == "wrong_reaction"
    assert result["attempts_left"] == MAX_ATTEMPTS - 1
    assert await svc.is_passed(7) is False


@pytest.mark.asyncio
async def test_too_many_failures_block_further_checks():
    svc = build_service()
    await svc.issue(7)

    for _ in range(MAX_ATTEMPTS):
        await svc.verify(7, new_reactions=[{"emoji": "🤮"}])

    blocked = await svc.verify(7, new_reactions=[{"emoji": "🔥"}])
    assert blocked["ok"] is False
    assert blocked["reason"] == "too_many"

    # Новая попытка сбрасывает счётчик.
    await svc.issue(7)
    fresh = await svc.get_state(7)
    assert fresh["attempts"] == 0
    assert fresh["status"] == "pending"


@pytest.mark.asyncio
async def test_expired_captcha_is_not_accepted():
    svc = build_service()
    state = await svc.issue(7)
    # Просрочиваем вручную.
    stored = svc.collection.docs[7]
    stored["expires_at"] = 1

    result = await svc.verify(7, new_reactions=[{"emoji": state["reaction"]}])
    assert result["ok"] is False
    assert result["reason"] == "expired"


@pytest.mark.asyncio
async def test_reaction_on_another_message_does_not_count():
    svc = build_service()
    state = await svc.issue(7)
    await svc.attach_message(7, message_id=555)

    result = await svc.verify(
        7, new_reactions=[{"emoji": state["reaction"]}], message_id=999
    )
    assert result["ok"] is False
    assert result["reason"] == "wrong_message"


@pytest.mark.asyncio
async def test_recorded_reaction_is_visible_to_the_button():
    """Кнопка читает то, что записало обновление реакции."""
    svc = build_service()
    state = await svc.issue(7)
    await svc.attach_message(7, 555)

    await svc.record_reaction(7, 555, [{"emoji": state["reaction"]}])

    stored = await svc.get_state(7)
    assert stored["seen_message_id"] == 555
    assert stored["seen_reactions"] == [state["reaction"]]


@pytest.mark.asyncio
async def test_new_attempt_does_not_inherit_seen_reactions():
    """Перевыдача сбрасывает seen_*: иначе кнопка засчитывала бы реакцию
    прошлой попытки, если новый эмодзи совпал со старым."""
    svc = build_service()
    state = await svc.issue(7)
    await svc.attach_message(7, 555)
    await svc.record_reaction(7, 555, [{"emoji": state["reaction"]}])

    await svc.issue(7)  # «начать заново» без keep_active

    stored = await svc.get_state(7)
    assert stored["seen_reactions"] == []
    assert stored["seen_message_id"] is None


@pytest.mark.asyncio
async def test_count_failure_false_keeps_the_attempt_counter():
    """Промах, уже учтённый обновлением, не сжигает попытку повторно."""
    svc = build_service()
    await svc.issue(7)

    result = await svc.verify(7, count_failure=False)

    assert result["ok"] is False
    assert result["attempts_left"] == MAX_ATTEMPTS
    assert (await svc.get_state(7))["attempts"] == 0


@pytest.mark.asyncio
async def test_state_read_error_does_not_lock_the_player_out():
    """Если база недоступна, is_passed честно отвечает False, но не падает."""
    svc = build_service()

    async def boom(query):
        raise RuntimeError("db down")

    svc.collection.find_one = boom
    assert await svc.is_passed(7) is False


@pytest.mark.asyncio
async def test_reactions_contain_handles_objects_and_dicts():
    svc = build_service()
    obj = NS(emoji="🔥")
    assert svc.reactions_contain([obj], "🔥") is True
    assert svc.reactions_contain([{"emoji": "🔥"}], "🔥") is True
    assert svc.reactions_contain([{"emoji": "👍"}], "🔥") is False
    assert svc.reactions_contain(None, "🔥") is False
    assert svc.reactions_contain([NS(emoji="👍"), obj], "🔥") is True


def test_normalize_reaction_strips_presentation_selectors():
    assert normalize_reaction(HEART_DISPLAY) == HEART_SERVER
    assert normalize_reaction(BOLT_DISPLAY) == BOLT_SERVER
    assert normalize_reaction(HEART_SERVER) == HEART_SERVER
    assert normalize_reaction("👍") == "👍"
    assert normalize_reaction(None) == ""
    assert normalize_reaction("") == ""


@pytest.mark.asyncio
async def test_server_bare_heart_matches_the_display_form_from_the_pool():
    """Реальный баг со скриншота игрока.

    Игрок ставил ❤️, Telegram присылал «❤» без U+FE0F, а пул ждал «❤️»
    с ним: сравнение побайтно отвергало верную реакцию на обоих путях.
    """
    svc = build_service()
    await svc.issue(7)
    svc.collection.docs[7]["reaction"] = HEART_DISPLAY
    await svc.attach_message(7, 555)

    result = await svc.verify(7, new_reactions=[NS(emoji=HEART_SERVER)], message_id=555)

    assert result["ok"] is True, "голая серверная форма обязана засчитываться"
    assert await svc.is_passed(7) is True


@pytest.mark.asyncio
async def test_selector_form_matches_when_the_server_adds_it():
    """Обратное направление: ждём голый ⚡, приходит форма с U+FE0F."""
    svc = build_service()
    await svc.issue(7)
    svc.collection.docs[7]["reaction"] = BOLT_SERVER

    result = await svc.verify(7, new_reactions=[{"emoji": BOLT_DISPLAY}])

    assert result["ok"] is True


@pytest.mark.asyncio
async def test_record_reaction_stores_the_normalized_form():
    svc = build_service()
    await svc.issue(7)
    await svc.attach_message(7, 555)

    await svc.record_reaction(7, 555, [{"emoji": HEART_DISPLAY}, NS(emoji="🔥")])

    stored = await svc.get_state(7)
    assert stored["seen_reactions"] == [HEART_SERVER, "🔥"]


# ---------------------------------------------------------------------------
# Повторная выдача капчи
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_second_message_keeps_the_same_challenge():
    """Второе сообщение не должно менять реакцию и гасить прошлую кнопку."""
    svc = build_service()
    first = await svc.issue(7)
    second = await svc.issue(7, keep_active=True)

    assert second["reaction"] == first["reaction"]
    assert second["nonce"] == first["nonce"]


@pytest.mark.asyncio
async def test_expired_challenge_is_replaced_on_new_request():
    svc = build_service()
    first = await svc.issue(7)
    svc.collection.docs[7]["expires_at"] = 1

    second = await svc.issue(7, keep_active=True)
    assert second["nonce"] != first["nonce"]
    assert second["expires_at"] > 1


@pytest.mark.asyncio
async def test_fresh_issue_without_keep_active_always_rotates():
    """Явный запрос новой попытки (кнопка «заново») обязан её обновить."""
    svc = build_service()
    first = await svc.issue(7)
    second = await svc.issue(7)
    assert second["nonce"] != first["nonce"]


# ---------------------------------------------------------------------------
# Блокировка после промахов не должна быть вечной
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_block_after_max_attempts_expires():
    svc = build_service()
    state = await svc.issue(7)
    for _ in range(MAX_ATTEMPTS):
        await svc.verify(7, new_reactions=[{"emoji": "🤮"}])

    # Срок блокировки записан — значит она снимется сама.
    stored = svc.collection.docs[7]
    assert stored["status"] == "failed"
    assert stored["expires_at"] > 1

    # Просрочили — проверка больше не считается вечной блокировкой.
    stored["expires_at"] = 1
    result = await svc.verify(7, new_reactions=[{"emoji": state["reaction"]}])
    assert result["reason"] == "expired", "истёкшая блокировка не должна держать навсегда"


@pytest.mark.asyncio
async def test_legacy_block_without_expiry_is_treated_as_expired():
    """Старые записи без срока не должны запирать игрока."""
    svc = build_service()
    await svc.issue(7)
    svc.collection.docs[7]["status"] = "failed"
    svc.collection.docs[7].pop("expires_at", None)

    result = await svc.verify(7, new_reactions="[]")
    assert result["reason"] == "expired"


# ---------------------------------------------------------------------------
# Отложенный диплинк
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_pending_start_args_survive_challenge_issue():
    """Ссылка, пришедшая до капчи, не должна теряться при её выдаче."""
    svc = build_service()
    await svc.save_pending_start_args(7, "ref_12345")
    await svc.issue(7)

    assert await svc.pop_pending_start_args(7) == "ref_12345"
    # Второй раз уже пусто: обработали один раз.
    assert await svc.pop_pending_start_args(7) is None
