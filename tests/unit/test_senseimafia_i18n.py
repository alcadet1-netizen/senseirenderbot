"""Мультиязычность SENSEI MAFIA (ru/en): ключи, карточки, переключение."""

from __future__ import annotations

import pytest

from src.domain.senseimafia import i18n as I
from src.domain.senseimafia import roles as R

# --------------------------------------------------------------------------
# Базовые гарантии словаря
# --------------------------------------------------------------------------

def test_langs_and_normalize():
    assert I.LANGS == ("ru", "en")
    assert I.DEFAULT_LANG == "ru"
    assert I.normalize_lang("en-US") == "en"
    assert I.normalize_lang("ru_RU") == "ru"
    assert I.normalize_lang(None) == "ru"
    assert I.normalize_lang("de") == "ru"  # неподдерживаемый → дефолт


def test_every_key_has_both_languages():
    """Каждый ключ существует в ru и en и не пустой."""
    assert I.TEXTS, "словарь текстов пуст"
    for key, pair in I.TEXTS.items():
        assert set(pair) >= {"ru", "en"}, f"{key}: нет языка"
        assert pair["ru"].strip(), f"{key}: пустой ru"
        assert pair["en"].strip(), f"{key}: пустой en"


def test_t_formats_and_fallback():
    assert I.t("ru", "btn_join") == I.TEXTS["btn_join"]["ru"]
    assert "{n}" not in I.t("ru", "start_need_min", n=5, m=2)
    assert "5" in I.t("ru", "start_need_min", n=5, m=2)
    # Неизвестный ключ — явная ошибка, а не тихий русский текст.
    with pytest.raises(KeyError):
        I.t("ru", "no_such_key_xyz")
    with pytest.raises(KeyError):
        I.t("en", "no_such_key_xyz")


# --------------------------------------------------------------------------
# Карточки и каталог ролей
# --------------------------------------------------------------------------

def test_role_card_english_full():
    card = R.role_card(R.Role.SHOGUN, "en")
    assert "Shogun" in card
    assert "final decision" in card.lower()
    assert "Победа мафии" not in card          # нет русского текста
    assert "Сёгун" not in card
    # RU-карточка по умолчанию не изменилась.
    ru = R.role_card(R.Role.SHOGUN)
    assert "Сёгун" in ru and "Shogun" not in ru


def test_role_card_english_never_leaks_russian():
    for role in R.ROLE_SPECS:
        card = R.role_card(role, "en")
        assert not any(ch in card for ch in "АОУЭИЯаоуэиыя"), (
            f"{role}: русские буквы в EN-карточке: {card[:80]}")


def test_roles_catalog_language():
    en = R.roles_catalog("en")
    assert "<b>👑 Town</b>" in en and "<b>👑 Town</b>" not in \
        R.roles_catalog("ru").replace("<b>👑 Town</b>", "")  # EN-заголовок
    assert "Мирный город" not in en
    assert not any(ch in en for ch in "АОУЭИЯаоуэиыя"), en[:120]
    ru = R.roles_catalog("ru")
    assert "Мирный город" in ru
    # Оба каталога содержат все 15 ролей (каждый на своём языке).
    for spec in R.ROLE_SPECS.values():
        assert R.spec_field(spec, "title", "en") in en
        assert spec.title in ru


def test_spec_field_language_lookup():
    spec = R.ROLE_SPECS[R.Role.SHOGUN]
    assert R.spec_field(spec, "title", "en") == "Shogun"
    assert R.spec_field(spec, "title", "ru") == spec.title
    assert R.spec_field(spec, "side", "en") in ("Mafia", "mafia")
    # Неизвестный язык → RU-значение поля.
    assert R.spec_field(spec, "title", "de") == spec.title


# --------------------------------------------------------------------------
# Язык партии: поле, сериализация, help/rules
# --------------------------------------------------------------------------

def test_game_lang_roundtrip():
    from src.domain.senseimafia.models import Game, Phase, Player
    from src.domain.senseimafia.serialize import game_from_doc, game_to_doc

    game = Game(555, 42)
    assert game.lang == "ru"
    game.lang = "en"
    game.phase = Phase.LOBBY
    game.players = [Player(user_id=42, name="A", username="a", seat=1)]
    doc = game_to_doc(game)
    assert doc["lang"] == "en"
    back = game_from_doc(doc)
    assert back is not None and back.lang == "en"


def test_help_and_rules_bilingual():
    from src.services.senseimafia_service import help_text, rules_text

    for fn in (help_text, rules_text):
        ru, en = fn("ru"), fn("en")
        assert ru != en
        assert not any(ch in en for ch in "АОУЭИЯаоуэиыя"), en[:120]
        assert "/sm" in en  # команды не переводятся, они общие


# --------------------------------------------------------------------------
# Переключение языка: /sm lang и кнопка 🌐
# --------------------------------------------------------------------------

CHAT = -100500
ORG = 7000
MEMBER = 7001


class _FakeLangBot:
    """Минимальный Bot для open_lobby/set_lang (aiogram-совместимые kwargs)."""

    def __init__(self):
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id, text, reply_markup=None,
                           parse_mode=None, **kw):
        self.sent.append((chat_id, text))

        class _M:
            message_id = len(self.sent)

        return _M()

    async def get_language_code(self, chat_id):
        return "en"

    async def pin_chat_message(self, chat_id, message_id, **kw):
        return True

    async def unpin_chat_message(self, chat_id, **kw):
        return True

    async def edit_message_text(self, text=None, business_connection_id=None,
                                chat_id=None, message_id=None,
                                reply_markup=None, **kw):
        assert message_id is not None, "edit без message_id — спам-режим"
        self.sent.append((chat_id, text))
        return True

    async def delete_message(self, chat_id, message_id):
        return True

    async def send_chat_action(self, chat_id, action, **kw):
        return True


async def _make_service():
    from src.services.senseimafia_service import SenseiMafiaService

    svc = SenseiMafiaService(None)
    bot = _FakeLangBot()
    await svc.open_lobby(bot, CHAT, ORG, "Org", "org", lang="en")
    return svc, bot


@pytest.mark.asyncio
async def test_open_lobby_defaults_to_client_language():
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    assert game is not None and game.lang == "en"
    # Окно набора опубликовано на EN — без кириллицы.
    _, last = bot.sent[-1]
    assert not any(ch in last for ch in "АОУЭИЯаоуэиыя"), last[:120]


@pytest.mark.asyncio
async def test_set_lang_toggles_and_refreshes_lobby():
    from src.domain.senseimafia.i18n import t

    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    assert game.lang == "en"
    # Не-организатор не может переключить.
    denied = await svc.set_lang(bot, CHAT, MEMBER, "ru")
    assert denied == t("en", "lang_only_org")
    # Организатор переключает на ru — тост и окно набора на русском.
    msg = await svc.set_lang(bot, CHAT, ORG, "ru")
    assert game.lang == "ru"
    assert msg == t("ru", "lang_set")
    _, last = bot.sent[-1]
    assert "Набор" in last
    # И обратно.
    msg = await svc.set_lang(bot, CHAT, ORG, "en")
    assert game.lang == "en" and msg == t("en", "lang_set")
    # Мусорный код — ошибка без смены языка.
    bad = await svc.set_lang(bot, CHAT, ORG, "de")
    assert bad == t("en", "lang_bad") and game.lang == "en"


@pytest.mark.asyncio
async def test_join_kb_has_language_toggle():
    svc, _bot = await _make_service()
    game = svc.get_game(CHAT)
    kb = svc._join_kb(game)
    codes = [btn.callback_data
             for row in kb.inline_keyboard for btn in row]
    assert any(c.endswith(":y:0") for c in codes), codes


@pytest.mark.asyncio
async def test_callback_y_requires_organizer_and_toggles():
    from src.domain.senseimafia.i18n import t

    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    assert game.lang == "en"
    denied = await svc.on_callback(bot, chat_id=CHAT, code="y", arg=0,
                                   user_id=MEMBER)
    assert denied == t("en", "lang_only_org") and game.lang == "en"
    ok = await svc.on_callback(bot, chat_id=CHAT, code="y", arg=0,
                               user_id=ORG)
    assert game.lang == "ru" and ok == t("ru", "lang_set")


# --------------------------------------------------------------------------
# Пользовательские тексты на языке партии
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_status_and_role_follow_game_lang():
    svc, bot = await _make_service()
    await svc.set_lang(bot, CHAT, ORG, "ru")
    assert "Активной игры" in svc.status_text(CHAT) or "набор" in \
        svc.status_text(CHAT)
    await svc.set_lang(bot, CHAT, ORG, "en")
    st = svc.status_text(CHAT)
    assert "No active" not in st  # игра есть
    assert "lobby" in st.lower() or "Players" in st or "phase" in st.lower()


@pytest.mark.asyncio
async def test_night_prompt_language():
    """Подсказка ночи собирается на языке партии (en — без кириллицы)."""
    from src.domain.senseimafia import engine as E
    from src.domain.senseimafia.models import NightKind, Phase

    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    game.lang = "en"
    game.phase = Phase.NIGHT
    game.cycle = 1
    # Сёгун за столом — у него ночное действие MAFIA.
    org = next(p for p in game.players if p.user_id == ORG)
    org.role = E.Role.SHOGUN
    org.alive = True
    prompt = svc._night_prompt(game, org, remaining=42)
    assert prompt is not None
    text, _kb = prompt
    assert "42" in text and "sec" in text
    assert not any(ch in text for ch in "АОУЭИЯаоуэиыя"), text[:120]
    # Русская партия — русский текст.
    game.lang = "ru"
    text_ru, _ = svc._night_prompt(game, org, remaining=42)
    assert "сек" in text_ru
    assert NightKind.MAFIA.value in ("mafia",)
