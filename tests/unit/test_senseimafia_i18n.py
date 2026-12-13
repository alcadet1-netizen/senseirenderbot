"""Мультиязычность SENSEI MAFIA (ru/en): ключи, карточки, переключение."""

from __future__ import annotations

import pytest

from src.domain.senseimafia import i18n as I
from src.domain.senseimafia import roles as R
from src.domain.senseimafia.models import Phase, Role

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
async def test_callback_y_dual_semantics():
    """🌐: организатор переключает язык чата, игрок — свой интерфейс."""
    from src.domain.senseimafia.i18n import t

    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    assert game.lang == "en"
    org = next(p for p in game.players if p.user_id == ORG)
    org.lang = "en"
    await svc.join(bot, CHAT, MEMBER, "Mike", "mike", lang="ru")
    member = next(p for p in game.players if p.user_id == MEMBER)
    # Игрок жмёт 🌐 — меняется ТОЛЬКО его язык, чат нет.
    msg = await svc.on_callback(bot, chat_id=CHAT, code="y", arg=0,
                                user_id=MEMBER)
    assert member.lang == "en" and game.lang == "en"
    assert msg == t("en", "my_lang_set", name=t("en", "lang_names"))
    # Организатор жмёт 🌐 — меняется язык чата, личный его — нет.
    msg = await svc.on_callback(bot, chat_id=CHAT, code="y", arg=0,
                                user_id=ORG)
    assert game.lang == "ru" and org.lang == "en"
    assert msg == t("ru", "lang_set")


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
    """Подсказка ночи собирается на ЯЗЫКЕ ИГРОКА (не партии)."""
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
    # Язык подсказки = язык игрока; у каждого игрока — свой.
    org.lang = "en"
    prompt = svc._night_prompt(game, org, remaining=42)
    assert prompt is not None
    text, _kb = prompt
    assert "42" in text and "sec" in text
    assert not any(ch in text for ch in "АОУЭИЯаоуэиыя"), text[:120]
    # Тот же игрок по-русски — русский текст, партия остаётся en.
    org.lang = "ru"
    text_ru, _ = svc._night_prompt(game, org, remaining=42)
    assert "сек" in text_ru
    assert game.lang == "en"
    assert NightKind.MAFIA.value in ("mafia",)


# --------------------------------------------------------------------------
# Улучшения: язык справочных текстов и живой ререндер при смене языка
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_top_and_stats_follow_requested_lang():
    """top/stats без партии рендерятся на языке вызова, не всегда ru."""
    svc, _bot = await _make_service()
    ru = await svc.top_text("ru")
    en = await svc.top_text("en")
    assert ru != en
    assert "недоступна" in ru
    assert "not available" in en
    ru_s = await svc.my_stats_text(1, lang="ru")
    en_s = await svc.my_stats_text(1, lang="en")
    assert "Статистика" in ru_s and "Stats" in en_s
    # Дефолт остался русским — существующие вызовы не меняются.
    assert "недоступна" in await svc.top_text()


def test_status_for_user_without_game_uses_client_lang():
    svc = None  # создаём синхронно: сервис не требует БД для этого пути
    from src.services.senseimafia_service import SenseiMafiaService
    svc = SenseiMafiaService(None)
    assert "No active game" in svc.status_for_user(42424242, lang="en")
    assert "Активной игры нет" in svc.status_for_user(42424242, lang="ru")


@pytest.mark.asyncio
async def test_my_lang_switch_refreshes_night_prompt_in_place():
    """Смена СВОЕГО языка посреди ночи перерисовывает подсказку."""
    import time as _time

    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    game.lang = "ru"
    game.phase = Phase.NIGHT
    game.cycle = 1
    org = next(p for p in game.players if p.user_id == ORG)
    org.lang = "ru"
    org.role = Role.SHOGUN
    org.alive = True
    prompt = svc._night_prompt(game, org, remaining=42)
    assert prompt is not None
    sent = await bot.send_message(ORG, prompt[0], reply_markup=prompt[1])
    svc._night_msgs.setdefault(CHAT, {})[ORG] = sent.message_id
    svc._night_started[CHAT] = _time.monotonic()
    edits_before = len(bot.sent)
    msg = await svc.set_my_lang(bot, CHAT, ORG, "en")
    assert org.lang == "en"
    assert game.lang == "ru"  # язык чата не изменился
    assert msg == I.t("en", "my_lang_set",
                      name=I.t("en", "lang_names"))
    # Подсказка отредактирована на месте и стала английской.
    assert len(bot.sent) > edits_before
    _, last = bot.sent[-1]
    assert not any(ch in last for ch in "АОУЭИЯаоуэиыя"), last[:120]
    assert "sec" in last


@pytest.mark.asyncio
async def test_lang_switch_rejected_when_game_ended():
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    game.phase = Phase.ENDED
    msg = await svc.set_lang(bot, CHAT, ORG, "ru")
    assert msg == I.t("en", "lang_ended")
    assert game.lang == "en"  # язык не изменился


@pytest.mark.asyncio
async def test_lang_switch_refreshes_vote_ballot():
    """Смена языка на голосовании перерисовывает бюллетень."""
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    game.lang = "ru"
    game.phase = Phase.DAY
    game.day_stage = "vote"
    kb = svc._vote_kb(game)
    sent = await bot.send_message(
        CHAT, I.t("ru", "vote_open", lock="X", tally="—"),
        reply_markup=kb)
    svc._vote_msg[CHAT] = sent.message_id
    svc._vote_deadline[CHAT] = __import__("time").monotonic() + 30
    msg = await svc.set_lang(bot, CHAT, ORG, "en")
    assert game.lang == "en" and msg == I.t("en", "lang_set")
    _, last = bot.sent[-1]
    assert "Voting in progress" in last or "vote" in last.lower()
    assert not any(ch in last for ch in "АОУЭИЯаоуэиыя"), last[:120]


# --------------------------------------------------------------------------
# Персональный язык: два игрока с разными языками в ОДНОЙ партии
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_join_stores_player_language_and_roundtrips():
    """Язык клиента при входе сохраняется в игроке и переживает снимок."""
    from src.domain.senseimafia.serialize import game_from_doc, game_to_doc

    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    await svc.join(bot, CHAT, MEMBER, "Mike", "mike", lang="en")
    player = next(p for p in game.players if p.user_id == MEMBER)
    assert player.lang == "en"
    # Организатор (open_lobby с языком клиента) — тоже.
    org = next(p for p in game.players if p.user_id == ORG)
    assert org.lang == "en"
    # Round-trip снимка: язык игрока едет в том же документе.
    doc = game_to_doc(game)
    back = game_from_doc(doc)
    assert back is not None
    assert next(p for p in back.players
                if p.user_id == MEMBER).lang == "en"


@pytest.mark.asyncio
async def test_two_players_see_own_language_simultaneously():
    """В одной партии: EN-игрок видит EN-подсказку, RU-игрок — RU."""
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    # Второй игрок входит ДО старта ночи (в наборе) на своём языке.
    await svc.join(bot, CHAT, MEMBER, "Mike", "mike", lang="ru")
    game.phase = Phase.NIGHT
    game.cycle = 1
    # Два игрока с РАЗНЫМИ языками за одним столом.
    en_player = next(p for p in game.players if p.user_id == ORG)
    en_player.role = Role.SHOGUN
    en_player.alive = True
    en_player.lang = "en"
    ru_player = next(p for p in game.players if p.user_id == MEMBER)
    ru_player.role = Role.SAMURAI
    ru_player.alive = True

    prompt_en = svc._night_prompt(game, en_player, remaining=42)
    prompt_ru = svc._night_prompt(game, ru_player, remaining=42)
    assert prompt_en is not None and prompt_ru is not None
    text_en, text_ru = prompt_en[0], prompt_ru[0]
    # Каждый видит СВОЙ язык, одновременно, в одной игре.
    assert "sec" in text_en and "Choose" in text_en
    assert not any(ch in text_en for ch in "АОУЭИЯаоуэиыя"), text_en[:120]
    assert "сек" in text_ru and "Выберите" in text_ru
    # Тосты движка — тоже персональные.
    ok, msg_en = sm_submit(en_player, game)
    ok, msg_ru = sm_submit(ru_player, game)
    assert "Action" in msg_en
    assert "Действие" in msg_ru or "принято" in msg_ru


def sm_submit(player, game):
    """Помощник: ночное действие игрока → (ok, msg) на ЕГО языке."""
    from src.domain.senseimafia import engine as E
    from src.domain.senseimafia.models import NightKind

    if player.role is Role.SHOGUN:
        return E.submit_night(game, player.user_id, NightKind.MAFIA, 2)
    return E.submit_night(game, player.user_id, NightKind.PROTECT, 2)


@pytest.mark.asyncio
async def test_set_my_lang_only_for_self():
    """Игрок меняет только свой язык; чат и другие — нет."""
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    assert game.lang == "en"
    # Не участник — отказ.
    denied = await svc.set_my_lang(bot, CHAT, 999999, "ru")
    assert denied == I.t("en", "night_not_in_game")
    # Участник меняет свой — язык чата не тронут.
    msg = await svc.set_my_lang(bot, CHAT, ORG, "ru")
    org = next(p for p in game.players if p.user_id == ORG)
    assert org.lang == "ru" and game.lang == "en"
    assert msg == I.t("ru", "my_lang_set", name=I.t("ru", "lang_names"))


@pytest.mark.asyncio
async def test_organizer_lang_and_player_lang_are_independent():
    """/sm lang организатора меняет чат; язык игрока живёт отдельно."""
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    org = next(p for p in game.players if p.user_id == ORG)
    org.lang = "ru"  # личный язык организатора — русский
    assert game.lang == "en"
    # Смена языка чата не трогает личный язык игрока.
    await svc.set_lang(bot, CHAT, ORG, "ru")
    assert game.lang == "ru"
    assert org.lang == "ru"
    await svc.set_lang(bot, CHAT, ORG, "en")
    assert game.lang == "en"
    assert org.lang == "ru"  # личный остался русским


# --------------------------------------------------------------------------
# Удобство: счётчик на языке игрока, /sm lang без аргументов, статус
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tally_in_prompt_uses_player_language():
    """Счётчик ронинов в подсказке Сёгуна — на ЯЗЫКЕ ИГРОКА, не чата."""
    svc, bot = await _make_service()
    game = svc.get_game(CHAT)
    game.lang = "ru"          # чат — русский
    game.phase = Phase.NIGHT
    game.cycle = 1
    org = next(p for p in game.players if p.user_id == ORG)
    org.role = Role.SHOGUN
    org.alive = True
    org.lang = "en"           # Сёгун — английский
    # Есть предложение ронина (цель — место #1, оно за столом) —
    # появляется строка счётчика.
    game.ronin_proposals[7001] = 1
    prompt = svc._night_prompt(game, org, remaining=42)
    assert prompt is not None
    text = prompt[0]
    assert "Proposal counter" in text or "for #" in text, text[:200]
    assert "Счётчик" not in text
    assert not any(ch in text for ch in "АОУЭИЯаоуэиыя"), text[:200]


def test_lang_status_shows_both_languages():
    from src.services.senseimafia_service import SenseiMafiaService

    service = SenseiMafiaService(None)
    # Без партии — только личный язык клиента.
    out = service.lang_status(123, 999, user_lang="en-US")
    assert "No game" in out and "EN" in out
    # С партией — оба.
    from src.domain.senseimafia import engine as E
    from src.domain.senseimafia.models import Phase, Player
    game = E.create_game(CHAT, ORG)
    game.phase = Phase.LOBBY
    game.lang = "ru"
    game.players = [Player(user_id=ORG, name="O", username="o",
                           seat=1, lang="en")]
    service._games[CHAT] = game
    out = service.lang_status(CHAT, ORG, user_lang="en")
    assert "RU" in out and "EN" in out
    assert "чат" in out.lower() or "Chat" in out or "чат" in out
    # Организатор видит язык чата ru и свой en.
    assert "Язык чата: RU" in out or "Chat language: RU" in out


@pytest.mark.asyncio
async def test_help_documents_lang_command():
    from src.services.senseimafia_service import help_text

    for lang in ("ru", "en"):
        assert "/sm lang" in help_text(lang), lang


# --------------------------------------------------------------------------
# No-game ответы — на языке клиента, а не всегда по-русски
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_game_errors_honor_client_language():
    """Отказы «игры нет» приходят на языке клиента (en → EN, без → ru)."""
    svc, bot = await _make_service()
    chat2 = 999001  # чат без партии
    assert (await svc.leave(bot, chat2, 42,
                            lang="en")).startswith("No active game")
    assert (await svc.start_now(bot, chat2, 42,
                                lang="en")).startswith("No open lobby")
    assert (await svc.cancel_request(bot, chat2, 42,
                                     lang="en")) == "No active game."
    assert (await svc.kick(bot, chat2, 42, "@x",
                           lang="en")) == "No active game."
    assert (await svc.stop(bot, chat2, lang="en")) == "No active game."
    # Без lang — прежний русский фолбэк (обратная совместимость).
    assert (await svc.leave(bot, chat2, 42)).startswith("Сейчас нет")
    # Статус/пресеты без партии — тоже на языке клиента.
    assert svc.status_text(chat2, "en").startswith("No active game")
    assert "preset" in svc.setup_text(chat2, "en").lower()
    assert "пресет" in svc.setup_text(chat2, "ru").lower()
    # Осиротевший черновик письма — на языке клиента.
    svc._drafts[42] = (chat2, 3)
    msg = await svc.submit_origami_text(bot, 42, "hi", lang="en")
    assert msg == "The night is over — the letter was not sent."


@pytest.mark.asyncio
async def test_set_lang_no_game_uses_client_language():
    svc, bot = await _make_service()
    msg = await svc.set_lang(bot, 999002, 42, "en", lang="en")
    assert msg.startswith("No open lobby")
    msg = await svc.set_my_lang(bot, 999002, 42, "en", lang="en")
    assert msg.startswith("No open lobby")


# --------------------------------------------------------------------------
# Премиум-ниндзя 🥷:6 id, везде в HTML-текстах, кроме кнопок
# --------------------------------------------------------------------------

def test_ninja_premium_registry_has_six_ids():
    from src.domain.senseimafia.emoji import PREMIUM_EMOJI, premium

    ids = PREMIUM_EMOJI["🥷"]
    assert ids == ("5463128289465867523", "5163410881547076764",
                   "6305120709035168006", "6030595135438327694",
                   "5474373248286223145", "5379917326785198359")
    out = premium("🥷")
    assert out.startswith('<a href="tg://emoji?id=')
    assert out.endswith(">🥷</a>")


def test_t_wraps_ninja_but_never_the_button():
    """Все игровые тексты — с премиум-ниндзей; подпись кнопки — обычный."""
    from src.domain.senseimafia.i18n import t

    for lang in ("ru", "en"):
        for key in ("lobby_title", "lobby_opened", "help_text",
                    "me_card_head", "role_dm_head"):
            out = t(lang, key, **({"n": 1, "mx": 9, "min": 5, "dur": "1:30",
                                   "seat": 1, "card": "c", "team": "t",
                                   "alive": ""} if key != "lobby_title" else {}))
            assert "tg://emoji?id=" in out, (lang, key)
            assert ">🥷</a>" in out, (lang, key)
    # Кнопка: Bot API не отдаёт entities в caption — остаётся обычный символ.
    for lang in ("ru", "en"):
        btn = t(lang, "btn_join")
        assert btn.startswith("🥷") and "tg://emoji" not in btn


def test_t_does_not_double_wrap_existing_premium():
    from src.domain.senseimafia.emoji import premium
    from src.domain.senseimafia.i18n import t

    already = premium("🥷")
    out = t("ru", "day_lynched", seat=3, name="Игрок",
            role=f" — {already} <b>Ниндзя</b>")
    assert out.count("tg://emoji?id=") == 1, out


def test_alert_text_flattens_premium_markup():
    """Тосты cb.answer — плоские: ссылка премиум-эмодзи не должна светиться."""
    from src.bot.handlers.senseimafia import _alert_text
    from src.domain.senseimafia.emoji import premium

    flat = _alert_text(f"{premium('🥷')} Привет <b>мир</b> &amp; ко")
    assert "<" not in flat and ">" not in flat
    assert "🥷" in flat and "Привет" in flat and "мир" in flat


def test_visuals_premiumize_covers_ninja():
    from src.core.visuals import Visuals

    out = Visuals.premiumize("🥷 в тени")
    assert "tg://emoji?id=" in out and out.endswith("в тени")
    assert out.count("tg://emoji?id=") == 1  # один вызов — одна ссылка


def test_role_card_and_catalog_carry_premium_ninja():
    from src.domain.senseimafia import Role, role_card, roles_catalog

    card = role_card(Role.NINJA, "ru")
    assert "tg://emoji?id=" in card and ">🥷</a>" in card
    cat = roles_catalog("en")
    assert "tg://emoji?id=" in cat
