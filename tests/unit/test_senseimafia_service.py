"""Синкей-мафия: сервис — набор, ЛС, колбэки кнопок, таймеры."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendChatAction

from src.domain import senseimafia as sm
from src.domain.senseimafia.models import NightAction
from src.services.senseimafia_service import (
    SenseiMafiaService,
    Timings,
    help_text,
    rules_text,
)

CHAT = -1005550001


def _forbidden(chat_id: int) -> TelegramForbiddenError:
    """Как Telegram отвечает, когда ЛС игроку закрыты."""
    return TelegramForbiddenError(
        method=SendChatAction(chat_id=chat_id, action="typing"),
        message="Forbidden: bot can't initiate conversation with user",
    )


class FakeMessage:
    def __init__(self, message_id: int):
        self.message_id = message_id


class FakeBot:
    """Минимальный Bot: записывает отправленное, умеет падать для некоторых."""

    def __init__(self, fail_users=()):
        self.fail_users = set(fail_users)
        self.sent: list[tuple[int, str]] = []
        self.sent_markup: list = []     # reply_markup каждого отправленного
        self.edited: list[tuple[int, int, str]] = []
        self.edited_markup: list = []   # reply_markup каждой правки
        self.deleted: list[tuple[int, int]] = []
        self.pinned: list[tuple[int, int]] = []
        self.unpinned: list[tuple[int, int | None]] = []
        self._seq = 0

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id in self.fail_users:
            raise RuntimeError("chat not found")
        self._seq += 1
        self.sent.append((chat_id, text))
        self.sent_markup.append(kwargs.get("reply_markup"))
        return FakeMessage(self._seq)

    async def send_chat_action(self, chat_id, action, **kwargs):
        if chat_id in self.fail_users:
            raise _forbidden(chat_id)
        return True

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return True

    async def pin_chat_message(self, chat_id, message_id, **kwargs):
        self.pinned.append((chat_id, message_id))
        return True

    async def unpin_chat_message(self, chat_id, message_id=None):
        self.unpinned.append((chat_id, message_id))
        return True

    async def edit_message_text(self, text=None, business_connection_id=None,
                                chat_id=None, message_id=None, **kwargs):
        # Сигнатура как в aiogram 3.13 (text, business_connection_id,
        # chat_id, message_id): позиционный вызов «text, chat_id,
        # message_id» обязан ловиться тестом, а не в проде.
        assert message_id is not None, "edit_message_text без message_id"
        self.edited.append((chat_id, message_id, text))
        self.edited_markup.append(kwargs.get("reply_markup"))


def make_service(**timing) -> SenseiMafiaService:
    base = {"join": 3600.0, "night": 3600.0, "monk": 3600.0,
            "vote": 3600.0, "veto": 3600.0,
            "discuss": 3600.0, "last_words": 0.05,
            # грейс-паузы в тестах выключены: раннее закрытие мгновенно
            "night_grace": 0.0, "vote_grace": 0.0}
    base.update(timing)
    service = SenseiMafiaService(timings=Timings(**base))
    # Решение по недобору в тестах — короткое (60с в проде).
    service._lobby_decide_seconds = 0.1
    return service


def make_game(service: SenseiMafiaService, roles: list[sm.Role]) -> sm.Game:
    game = sm.create_game(CHAT, 1)
    for i in range(len(roles)):
        ok, msg = sm.add_player(game, 2000 + i, f"P{i}", None)
        assert ok, msg
    sm.assign_roles(game, roles)
    service._games[CHAT] = game
    return game


ROSTER = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI, sm.Role.SAMURAI,
          sm.Role.MONK, sm.Role.BONSAI]


async def test_join_rejects_when_dm_unreachable():
    service = make_service()
    bot = FakeBot(fail_users={3001})
    try:
        reply = await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        assert "Набор" in reply
        reply = await service.join(bot, CHAT, 3001, "Молчун", None)
        assert "ЛС" in reply
        game = service.get_game(CHAT)
        assert [p.user_id for p in game.players] == [3000]
    finally:
        await service.shutdown()


async def test_join_success_updates_lobby_counter():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        reply = await service.join(bot, CHAT, 3001, "Игрок", "player")
        assert "присоединились" in reply
        game = service.get_game(CHAT)
        assert len(game.players) == 2
        # Счётчик набора перерисован в чате.
        assert any(chat == CHAT and "2/15" in text
                   for chat, text in bot.sent if "Набор" in text) or bot.edited
    finally:
        await service.shutdown()


async def test_start_requires_minimum_players():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        reply = await service.start_now(bot, CHAT, 3000)
        assert "минимум" in reply
        assert service.get_game(CHAT).phase is sm.Phase.LOBBY
    finally:
        await service.shutdown()


async def test_full_start_deals_roles_and_opens_first_night():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        for uid in range(3001, 3005):
            await service.join(bot, CHAT, uid, f"Игрок{uid}", None)
        reply = await service.start_now(bot, CHAT, 3000)
        assert "запущена" in reply

        game = service.get_game(CHAT)
        assert all(p.role is not None for p in game.players)
        # Даём циклу стартовать: первая ночь открывается сразу.
        for _ in range(50):
            await asyncio.sleep(0.005)
            if game.phase is sm.Phase.NIGHT:
                break
        assert game.phase is sm.Phase.NIGHT
        assert game.cycle == 1
        # Каждый получил карточку роли, а активоры ночи — ещё и приглашение.
        role_cards = [t for _, t in bot.sent if "Игра начинается" in t]
        assert len(role_cards) == 5
        night_prompts = [t for _, t in bot.sent
                         if "Выберите" in t or "защитить" in t]
        assert night_prompts
    finally:
        await service.shutdown()


async def test_lobby_closes_automatically_when_too_few():
    service = make_service(join=0.05)
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        await asyncio.sleep(0.2)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.ENDED
        # Итог — правка самого окна набора (снятие клавиатуры).
        assert any("Набор закрыт" in text for _, _, text in bot.edited)
    finally:
        await service.shutdown()


async def test_night_callbacks_complete_and_origami_draft():
    service = make_service()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    try:
        sm.begin_night(game)
        sensei = next(p for p in game.players if p.role is sm.Role.SENSEI)
        samurai = next(p for p in game.players if p.role is sm.Role.SAMURAI)
        shogun = next(p for p in game.players if p.role is sm.Role.SHOGUN)
        target = next(p.seat for p in game.players if p is not sensei)

        reply = await service.on_callback(
            bot, chat_id=CHAT, code="c", arg=target, user_id=sensei.user_id)
        assert "принято" in reply.lower() or "Действие" in reply
        assert not sm.night_complete(game)

        reply = await service.on_callback(
            bot, chat_id=CHAT, code="p", arg=target, user_id=samurai.user_id)
        assert reply
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="m", arg=target, user_id=shogun.user_id)
        assert reply
        assert sm.night_complete(game)

        # Оригами: выбор адресата открывает черновик, текст закрывает его.
        game2_roles = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.ORIGAMI,
                       sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI]
        service._games.pop(CHAT, None)
        game = make_game(service, game2_roles)
        sm.begin_night(game)
        origami = next(p for p in game.players if p.role is sm.Role.ORIGAMI)
        addr = next(p.seat for p in game.players if p is not origami)
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="o", arg=addr, user_id=origami.user_id)
        assert "текст" in reply.lower()
        assert service.has_draft(origami.user_id)
        reply = await service.submit_origami_text(
            bot, origami.user_id, "анонимка")
        assert "принято" in reply.lower()
        assert not service.has_draft(origami.user_id)
        action = game.night.get(origami.user_id)
        assert action is not None and action.text == "анонимка"
    finally:
        await service.shutdown()


async def test_vote_callbacks_and_tally():
    service = make_service()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    try:
        sm.begin_day(game)
        # Сервис открывает голосование на этапе «vote» — без него
        # кнопка закрыта (защита от протухших бюллетеней после рестарта).
        game.day_stage = "vote"
        emperor_like = game.players[0]  # голос любого игрока
        victim = game.players[3]
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="v", arg=victim.seat,
            user_id=emperor_like.user_id)
        assert "Ваш голос" in reply
        assert game.votes[emperor_like.user_id] == victim.seat

        reply = await service.on_callback(
            bot, chat_id=CHAT, code="a", arg=0, user_id=emperor_like.user_id)
        assert "воздержались" in reply.lower()
        assert game.votes[emperor_like.user_id] == 0
    finally:
        await service.shutdown()


async def test_veto_callback_only_for_daimyo():
    service = make_service()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    try:
        sm.begin_day(game)
        ordinary = next(p for p in game.players if p.role is sm.Role.BONSAI)
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="t", arg=1, user_id=ordinary.user_id)
        assert "Даймё" in reply
        assert CHAT not in service._veto_answer

        daimyo_roles = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.DAIMYO,
                        sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI]
        service._games.pop(CHAT, None)
        game = make_game(service, daimyo_roles)
        sm.begin_day(game)
        game.day_stage = "veto"  # ответ Даймё принимается только в окне вето
        daimyo = next(p for p in game.players if p.role is sm.Role.DAIMYO)
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="t", arg=1, user_id=daimyo.user_id)
        assert "отменено" in reply
        assert service._veto_answer[CHAT] is True
        # Повторный ответ не проходит.
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="t", arg=0, user_id=daimyo.user_id)
        assert "принят" in reply
    finally:
        await service.shutdown()


async def test_monk_callback_sets_protection_and_wakes_loop():
    service = make_service()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    try:
        sm.begin_day(game)
        # Сервис открывает этап Монаха (day_stage) перед его подсказкой.
        game.day_stage = "monk"
        monk = next(p for p in game.players if p.role is sm.Role.MONK)
        target = next(p.seat for p in game.players if p is not monk)
        reply = await service.on_callback(
            bot, chat_id=CHAT, code="w", arg=target, user_id=monk.user_id)
        assert "под защитой" in reply
        assert game.monk_protected == target
    finally:
        await service.shutdown()


async def test_status_stop_and_unknown_command_flow():
    service = make_service()
    bot = FakeBot()
    try:
        assert "Активной игры нет" in service.status_text(CHAT)
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        assert "набор" in service.status_text(CHAT)
        reply = await service.stop(bot, CHAT)
        assert "остановлена" in reply
        assert service.get_game(CHAT) is None
        reply = await service.stop(bot, CHAT)
        assert "нет" in reply
    finally:
        await service.shutdown()


async def test_callback_for_missing_game_is_safe():
    service = make_service()
    bot = FakeBot()
    reply = await service.on_callback(bot, chat_id=CHAT, code="v", arg=1,
                                      user_id=1)
    assert "не идёт" in reply
    await service.shutdown()


def test_help_and_rules_mention_core_commands_and_sides():
    text = help_text()
    assert "/sm start" in text and "/sm roles" in text
    rules = rules_text()
    assert "Император" in rules and "Гейша" in rules
    assert "мафии" in rules.lower() or "мафия" in rules.lower()


def test_role_catalog_covers_all_fifteen_roles():
    catalog = sm.roles_catalog()
    for spec in sm.ROLE_SPECS.values():
        assert spec.title in catalog, spec.title
        assert spec.emoji in catalog, spec.emoji


async def _wait_phase(game: sm.Game, phase: sm.Phase, timeout: float = 5.0):
    for _ in range(int(timeout / 0.01)):
        if game.phase is phase:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"phase {phase} not reached, got {game.phase}")


async def test_full_game_night_day_vote_and_finish():
    """Сквозной прогон: ночь, обсуждение, голосование, финал."""
    service = make_service(night=0.5, monk=0.5, vote=0.5, veto=0.5,
                           discuss=0.5)
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        for uid in range(3001, 3006):  # стартер + 5 = 6 игроков (в колоде Монах)
            await service.join(bot, CHAT, uid, f"Игрок{uid}", None)
        await service.start_now(bot, CHAT, 3000)
        game = service.get_game(CHAT)

        # --- Ночь: Сёгун убивает Бонсая (город ещё в силе) ---
        await _wait_phase(game, sm.Phase.NIGHT)
        by_role = {p.role: p for p in game.players}
        victim = by_role[sm.Role.BONSAI]
        samurai = by_role[sm.Role.SAMURAI]
        sensei = by_role[sm.Role.SENSEI]
        shogun = by_role[sm.Role.SHOGUN]
        monk = by_role[sm.Role.MONK]
        ronin = by_role[sm.Role.RONIN]

        await service.on_callback(bot, chat_id=CHAT, code="m",
                                  arg=victim.seat, user_id=shogun.user_id)
        await service.on_callback(bot, chat_id=CHAT, code="p",
                                  arg=shogun.seat, user_id=samurai.user_id)
        await service.on_callback(bot, chat_id=CHAT, code="c",
                                  arg=ronin.seat, user_id=sensei.user_id)
        # Ронин необязателен, но пусть предложит жертву.
        await service.on_callback(bot, chat_id=CHAT, code="r",
                                  arg=victim.seat, user_id=ronin.user_id)

        # --- День: обсуждение → Монах → голосование ---
        await _wait_phase(game, sm.Phase.DAY)
        assert game.day_stage == "discuss"
        for player in list(sm.alive_players(game)):
            await service.on_callback(bot, chat_id=CHAT, code="g",
                                      arg=0, user_id=player.user_id)
        for _ in range(500):
            if game.day_stage == "monk":
                break
            await asyncio.sleep(0.01)
        assert game.day_stage == "monk"
        await service.on_callback(bot, chat_id=CHAT, code="w",
                                  arg=shogun.seat, user_id=monk.user_id)
        # Ждём, пока цикл откроет голосование (этап «vote»).
        for _ in range(500):
            if game.day_stage == "vote":
                break
            await asyncio.sleep(0.01)
        assert game.day_stage == "vote"
        target = sensei
        for player in list(sm.alive_players(game)):
            await service.on_callback(bot, chat_id=CHAT, code="v",
                                      arg=target.seat,
                                      user_id=player.user_id)

        await _wait_phase(game, sm.Phase.ENDED, timeout=5.0)

        texts = [t for _, t in bot.sent]
        assert any("Наступает день" in t for t in texts)          # итоги ночи
        assert any("💀" in t and "Бонсай" in t for t in texts)    # смерть раскрыта
        assert any("Казнён" in t for t in texts)                  # итог дня
        assert any("Побеждает мафия" in t for t in texts)         # финал
        assert any("Роспись ролей" in t for t in texts)
        assert any("/sm top" in t for t in texts)                 # ссылка на топ
        # Роспись раскрывает всех, включая выведенного из игры Сенсея.
        roster_msg = next(t for t in texts if "Роспись ролей" in t)
        for name in ("Сёгун", "Ронин", "Монах", "Сенсей", "Самурай", "Бонсай"):
            assert name in roster_msg
        assert not victim.alive and not sensei.alive
        assert shogun.alive  # под защитой Монаха пережил голосование
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# Визуал: набор, бюллетень, статус, ночные кнопки
# --------------------------------------------------------------------------

async def test_lobby_visuals_progress_bar_and_leave_button():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        await service.join(bot, CHAT, 3001, "Игрок", None)
        game = service.get_game(CHAT)
        text = service._lobby_text(game)
        assert "▓▓" in text and "░" in text          # прогресс-бар набора
        assert "Организатор" in text
        plain = text.replace("<b>", "").replace("</b>", "")
        assert "2/15" in plain
        labels = [b.text for row in service._join_kb(
            service.get_game(CHAT)).inline_keyboard
                  for b in row]
        assert any("Вступить" in t for t in labels)
        assert any("Покинуть" in t for t in labels)
    finally:
        await service.shutdown()


async def test_leave_button_removes_player_from_lobby():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        await service.join(bot, CHAT, 3001, "Игрок", None)
        game = service.get_game(CHAT)
        assert len(game.players) == 2
        reply = await service.on_callback(bot, chat_id=CHAT, code="l",
                                          arg=0, user_id=3001)
        assert "вышли" in reply
        assert len(game.players) == 1
        # Во время активной фазы кнопка набора ничего не ломает.
        game.phase = sm.Phase.NIGHT
        reply = await service.on_callback(bot, chat_id=CHAT, code="l",
                                          arg=0, user_id=3000)
        assert "набора" in reply
    finally:
        await service.shutdown()


def test_vote_kb_shows_monk_lock_and_tally_bars():
    service = make_service()
    game = make_game(service, ROSTER)
    game.phase = sm.Phase.DAY
    game.cycle = 1
    game.day_stage = "vote"
    monk = next(p for p in game.players if p.role is sm.Role.MONK)
    protected = next(p for p in game.players if p is not monk)
    ok, _ = sm.submit_monk(game, monk.user_id, protected.seat)
    assert ok

    labels = [b.text for row in service._vote_kb(game).inline_keyboard
              for b in row]
    assert any(t.startswith("🔒") and f"#{protected.seat}" in t
               for t in labels)

    alive = sm.alive_players(game)
    victim = next(p for p in alive if p.seat != protected.seat)
    assert sm.cast_vote(game, alive[0].user_id, victim.seat)[0]
    assert sm.cast_vote(game, alive[1].user_id, victim.seat)[0]
    tally = sm.tally_votes(game)
    text = service._tally_text(game, tally)
    assert "▓" in text                            # столбец голосов
    assert "проголосовали" in text and "2/6" in text
    closed = service._tally_text(game, tally, closed=True)
    assert "Итог голосования" in closed and "2/6" in closed


def test_status_shows_phase_icons_and_dead_marks():
    service = make_service()
    game = make_game(service, ROSTER)
    game.phase = sm.Phase.NIGHT
    game.cycle = 1
    victim = game.players[-1]
    sm.apply_lynch(game, victim.seat, rng=service._rng)
    text = service.status_text(CHAT)
    assert "ночь 1" in text
    assert "🌙" in text and "tg://emoji?id=" in text   # премиум-эмодзи фазы
    assert "💀" in text                           # погибший виден за столом

    game.phase = sm.Phase.DAY
    game.day_stage = "vote"
    day = service.status_text(CHAT)
    assert "день 1" in day and "☀️" in day and "tg://emoji?id=" in day


def test_night_prompt_marks_current_choice_on_button():
    service = make_service()
    game = make_game(service, ROSTER)
    game.phase = sm.Phase.NIGHT
    game.cycle = 1
    samurai = next(p for p in game.players if p.role is sm.Role.SAMURAI)
    target = next(p for p in game.players if p is not samurai)
    sm.submit_night(game, samurai.user_id, sm.NightKind.PROTECT, target.seat)
    prompt = service._night_prompt(game, samurai)
    assert prompt is not None
    labels = [b.text for row in prompt[1].inline_keyboard for b in row]
    assert any(t.startswith("✅") and f"#{target.seat}" in t for t in labels)
    # Остальные кнопки без отметки.
    others = [t for t in labels if not t.startswith("✅")]
    assert len(others) == len(labels) - 1


# --------------------------------------------------------------------------
# Кнопка «Вступить»: отказы видны, окно не «замёрзает», стоп снимает кнопки
# --------------------------------------------------------------------------

async def test_join_dm_failure_announced_in_chat_once():
    """Игрок без открытых ЛС получает понятный отказ и объявление в чате
    (один раз), стол при этом не вырастает."""
    service = make_service()
    bot = FakeBot(fail_users={3001})
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        reply = await service.join(bot, CHAT, 3001, "Молчун", None)
        assert "ЛС" in reply
        warns = [t for c, t in bot.sent
                 if c == CHAT and "не может вступить" in t]
        assert len(warns) == 1
        # Повторные нажатия не спамят в чат.
        reply = await service.join(bot, CHAT, 3001, "Молчун", None)
        assert "ЛС" in reply
        warns = [t for c, t in bot.sent
                 if c == CHAT and "не может вступить" in t]
        assert len(warns) == 1
        assert len(service.get_game(CHAT).players) == 1
    finally:
        await service.shutdown()


class BrokenEditBot(FakeBot):
    """Правка сообщений невозможна (сообщение удалено/недоступно)."""

    async def edit_message_text(self, text=None, business_connection_id=None,
                                chat_id=None, message_id=None, **kwargs):
        raise RuntimeError("message can't be edited")


async def test_lobby_refresh_reposts_when_edit_broken():
    """Если окно набора не редактируется — публикуется новое, а не тишина."""
    service = make_service()
    bot = BrokenEditBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        lobby_sends = [t for c, t in bot.sent if c == CHAT]
        assert len(lobby_sends) == 1
        await service.join(bot, CHAT, 3001, "Игрок", None)
        lobby_sends = [t for c, t in bot.sent
                       if c == CHAT and "Набор" in t]
        assert len(lobby_sends) == 2              # окно перепубликовано
        assert "<b>2</b>/15" in lobby_sends[1]    # счётчик свежий
        # id нового окна (1 — исходное, 2 — ЛС-проба, 3 — перепубликация)
        assert service._lobby_msg[CHAT] == 3
        assert len(service.get_game(CHAT).players) == 2
    finally:
        await service.shutdown()


async def test_stop_removes_lobby_keyboard():
    """После /sm stop кнопка «Вступить» на старом окне снимается."""
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        first_id = service._lobby_msg[CHAT]
        await service.stop(bot, CHAT)
        assert service._lobby_msg.get(CHAT) is None
        closed = [(mid, text, markup)
                  for (c, mid, text), markup
                  in zip(bot.edited, bot.edited_markup, strict=True)
                  if c == CHAT and mid == first_id]
        assert closed and closed[-1][1].startswith("🛑")
        assert closed[-1][2] is None               # клавиатура снята
    finally:
        await service.shutdown()


async def test_join_button_answers_alert_even_on_error():
    """Ошибка входа по кнопке — видимый алерт, а не «тихое кручение»."""
    from types import SimpleNamespace

    from src.bot.handlers.senseimafia import sm_callback

    service = make_service()

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    service.join = boom  # type: ignore[method-assign]
    container = SimpleNamespace(senseimafia_service=service)

    class CB:
        data = f"sm:{CHAT}:j:0"
        message = SimpleNamespace(chat=SimpleNamespace(id=CHAT))
        from_user = SimpleNamespace(id=3001, full_name="X", username=None)

        def __init__(self):
            self.answers = []

        async def answer(self, text=None, show_alert=False):
            self.answers.append((text, show_alert))

    cb = CB()
    await sm_callback(cb, container=container, bot=FakeBot())
    assert cb.answers, "кнопка обязана получить ответ"
    text, alert = cb.answers[0]
    assert alert is True
    assert "Ошибка" in text


async def test_join_button_success_is_alert_and_updates_window():
    from types import SimpleNamespace

    from src.bot.handlers.senseimafia import sm_callback

    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        container = SimpleNamespace(senseimafia_service=service)

        class CB:
            data = f"sm:{CHAT}:j:0"
            message = SimpleNamespace(chat=SimpleNamespace(id=CHAT))
            from_user = SimpleNamespace(id=3001, full_name="Игрок",
                                        username="player")

            def __init__(self):
                self.answers = []

            async def answer(self, text=None, show_alert=False):
                self.answers.append((text, show_alert))

        cb = CB()
        await sm_callback(cb, container=container, bot=bot)
        text, alert = cb.answers[0]
        assert alert is True
        assert "присоединились" in text
        assert len(service.get_game(CHAT).players) == 2
        # Окно набора перерисовано (правкой) со счётчиком 2.
        assert any("Набор" in t and "<b>2</b>/15" in t
                   for c, _, t in bot.edited if c == CHAT)
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# Старт: тихая проверка ЛС — без карточки не играют, набор не рвётся
# --------------------------------------------------------------------------

async def test_start_prunes_unreachable_and_reopens_lobby():
    """ЛС закрылись после входа: игрок выбывает ДО раздачи, а при
    нехватке людей набор продолжается, а не падает."""
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        for uid in (3001, 3002, 3003, 3004):
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        assert len(service.get_game(CHAT).players) == 5
        # ЛС закрылись ПОСЛЕ успешного входа.
        bot.fail_users.add(3004)

        reply = await service.start_now(bot, CHAT, 3000)
        game = service.get_game(CHAT)
        assert game.phase is sm.Phase.LOBBY              # старт отменён
        assert all(p.user_id != 3004 for p in game.players)
        assert len(game.players) == 4
        assert "отменён" in reply

        texts = [t for c, t in bot.sent if c == CHAT]
        assert any("Без ЛС не играют" in t for t in texts)
        assert any("Старт отменён" in t for t in texts)
        # Набор продолжается: следящая задача и окно на месте.
        assert CHAT in service._lobby_tasks
        assert not service._lobby_tasks[CHAT].done()
        assert service._lobby_msg.get(CHAT) is not None
    finally:
        await service.shutdown()


async def test_start_proceeds_after_prune_when_enough():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        for uid in range(3001, 3006):          # 6 игроков
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        bot.fail_users.add(3005)               # ЛС закрылись после входа

        reply = await service.start_now(bot, CHAT, 3000)
        assert "запущена" in reply
        game = service.get_game(CHAT)
        assert all(p.user_id != 3005 for p in game.players)
        assert len(game.players) == 5          # MIN — по краю, старт идёт
        cards = [t for _, t in bot.sent if "Игра начинается" in t]
        assert len(cards) == 5                 # карточки только оставшимся
        await _wait_phase(game, sm.Phase.NIGHT)
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# _wait: грейс-пауза (обещание правил «можно менять») и статус-наблюдатель
# --------------------------------------------------------------------------

async def test_wait_grace_slides_on_change_then_closes():
    """После «все сходились» окно живёт ещё grace секунд; смена решения
    продлевает паузу — последний проголосовавший не теряет право менять."""
    service = make_service()
    state = {"done": False}
    start = time.monotonic()

    async def run() -> float:
        await service._wait(CHAT, 30.0, lambda: state["done"], grace=0.25)
        return time.monotonic() - start

    task = asyncio.create_task(run())
    await asyncio.sleep(0.05)
    state["done"] = True
    service._signal(CHAT)               # «все сходились» — пошла пауза
    await asyncio.sleep(0.08)
    state["done"] = False               # игрок изменил решение
    service._signal(CHAT)
    await asyncio.sleep(0.05)
    assert not task.done()              # условие снято — окно живёт

    state["done"] = True
    service._signal(CHAT)
    closed_at = time.monotonic()
    await asyncio.wait_for(task, timeout=2.0)
    assert time.monotonic() - closed_at >= 0.2   # grace от последнего сигнала


async def test_wait_without_grace_returns_immediately():
    service = make_service()
    service._signal(CHAT)
    start = time.monotonic()
    await service._wait(CHAT, 30.0, lambda: True)
    assert time.monotonic() - start < 0.1


def test_status_text_night_pending_and_dead_marks():
    """Статус — наблюдательская сводка: погибшие отмечены, видно, чьих
    ходов ждут (то же публикует и напоминание в чате — без новых утечек)."""
    service = make_service()
    game = make_game(service, ROSTER)
    sm.begin_night(game)
    game.players[5].alive = False       # BONSAI погиб — метка 💀

    text = service.status_text(CHAT)
    assert "💀" in text
    assert "⏳ Ждём ходы:" in text

    for uid in sm.night_required(game):
        game.night[uid] = NightAction(
            actor_id=uid, kind=sm.NightKind.CHECK, target=1)
    text = service.status_text(CHAT)
    assert "Все действия приняты" in text
    assert "Ждём ходы" not in text


def test_status_text_vote_progress_and_leader():
    service = make_service()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "vote"

    text = service.status_text(CHAT)
    assert "Проголосовали: <b>0/6</b>" in text

    voter = game.players[0]
    ok, _msg = sm.cast_vote(game, voter.user_id, game.players[1].seat)
    assert ok
    text = service.status_text(CHAT)
    assert "Проголосовали: <b>1/6</b>" in text
    assert "Лидирует" in text


# --------------------------------------------------------------------------
# Длительность набора (/sm 10) и запрет второго сбора
# --------------------------------------------------------------------------

async def test_open_lobby_custom_duration_and_single_window():
    """join_seconds=600 → окно на 10 минут; второй сбор не открывается
    и не двигает сроки первого."""
    service = make_service()
    bot = FakeBot()
    try:
        reply = await service.open_lobby(bot, CHAT, 3000, "Орг", None,
                                         join_seconds=600.0)
        assert "10 мин" in reply
        _started, duration = service._lobby_window[CHAT]
        assert duration == 600.0
        texts = [t for c, t in bot.sent if c == CHAT]
        assert any("10 мин" in t for t in texts)   # окно набора

        sent_before = len(bot.sent)
        reply2 = await service.open_lobby(bot, CHAT, 3001, "Другой", None,
                                          join_seconds=120.0)
        assert "Набор уже открыт" in reply2
        assert "второй набор не откроется" in reply2
        assert len(bot.sent) == sent_before        # без нового сообщения
        assert len(service._lobby_tasks) == 1      # и без второй задачи
        assert service._lobby_window[CHAT][1] == 600.0  # срок не сдвинулся
        assert "осталось" in reply2
    finally:
        await service.shutdown()


async def test_lobby_watch_respects_custom_duration():
    """Автозакрытие идёт по окну сбора, а не по Timings.join (в тестах
    он3600 — при ошибке тест просто не дождётся закрытия)."""
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None,
                                 join_seconds=0.3)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            game = service.get_game(CHAT)
            if game is None or game.phase is sm.Phase.ENDED:
                break
            await asyncio.sleep(0.05)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.ENDED
        # Закрытие — правка окна набора, а не новое сообщение.
        texts = [t for c, _m, t in bot.edited if c == CHAT]
        assert any("Набор закрыт" in t for t in texts)
    finally:
        await service.shutdown()


async def test_status_text_lobby_shows_remaining():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None,
                                 join_seconds=600.0)
        text = service.status_text(CHAT)
        assert "набор игроков" in text
        assert "осталось 10 мин" in text
    finally:
        await service.shutdown()


def test_resolve_sm_args_custom_minutes():
    """Парсинг /sm: цифра — набор на N минут; кривые значения — ошибка."""
    from src.bot.handlers.senseimafia import resolve_sm_args

    assert resolve_sm_args(["10"]) == ("start", 10, None, False)
    assert resolve_sm_args(["start", "5"]) == ("start", 5, None, False)
    assert resolve_sm_args(["старт", "30"]) == ("start", 30, None, False)
    assert resolve_sm_args(["join"]) == ("join", None, None, False)
    assert resolve_sm_args(["start"]) == ("start", None, None, False)
    assert resolve_sm_args([]) == ("", None, None, False)

    assert resolve_sm_args(["start", "quick"]) == ("start", None, None, True)
    assert resolve_sm_args(["start", "быстро"])[3] is True
    # Комбинации: минуты + quick в любом порядке, мусор — ошибка.
    assert resolve_sm_args(["start", "10", "quick"]) == (
        "start", 10, None, True)
    assert resolve_sm_args(["10", "quick"]) == ("start", 10, None, True)
    assert resolve_sm_args(["start", "quick", "15"]) == (
        "start", 15, None, True)
    assert resolve_sm_args(["start", "10", "фу"])[2] is not None
    assert resolve_sm_args(["start", "-3"])[2] is not None

    for bad in (["0"], ["61"], ["start", "0"], ["start", "999"]):
        action, minutes, error, _q = resolve_sm_args(bad)
        assert (action, minutes) == ("", None) and error
    action, minutes, error, _q = resolve_sm_args(["start", "abc"])
    # Ошибка парсинга — ключ i18n; рендерится на языке вызывающего.
    assert (action, minutes) == ("", None) and error == "cmd_duration_bad"
    from src.domain.senseimafia.i18n import t
    assert "минут" in t("ru", error)
    assert "minutes" in t("en", error)


# --------------------------------------------------------------------------
# Приоритет 1: ночной чат мафии (состав, советы Сёгуна)
# --------------------------------------------------------------------------

def test_night_prompt_mafia_header_hides_ninja():
    """Заголовок ночи для мафии: состав (без Ниндзы), живые, кандидаты."""
    service = make_service()
    roles = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.NINJA,
             sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.MONK]
    game = make_game(service, roles)
    sm.begin_night(game)
    shogun = next(p for p in game.players if p.role is sm.Role.SHOGUN)
    ronin = next(p for p in game.players if p.role is sm.Role.RONIN)
    ninja = next(p for p in game.players if p.role is sm.Role.NINJA)

    text, _kb = service._night_prompt(game, shogun, remaining=120)
    assert "⏱ Осталось ≈120 сек" in text
    mline = next(line for line in text.split("\n")
                 if "Состав мафии" in line)
    assert f"#{shogun.seat}" in mline and f"#{ronin.seat}" in mline
    assert f"#{ninja.seat}" not in mline          # Ниндзя скрыт
    cline = next(line for line in text.split("\n")
                 if "Кандидаты" in line)
    assert f"#{ninja.seat}" in cline              # для всех он «город»
    assert "Живые:" in text

    # Ронин и Ниндзя видят тот же заголовок (ночь-чат мафии).
    for viewer in (ronin, ninja):
        vtext, _ = service._night_prompt(game, viewer)
        assert "Состав мафии" in vtext


async def test_ronin_advice_reaches_shogun_separate_message():
    """Ронин голосует → Сёгун видит совет в отдельном сообщении;
    Ниндза советует анонимно; финальный выбор жертвы — за Сёгуном."""
    service = make_service()
    bot = FakeBot()
    roles = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.NINJA,
             sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI]
    game = make_game(service, roles)
    sm.begin_night(game)
    shogun = next(p for p in game.players if p.role is sm.Role.SHOGUN)
    ronin = next(p for p in game.players if p.role is sm.Role.RONIN)
    ninja = next(p for p in game.players if p.role is sm.Role.NINJA)
    victim = next(p for p in game.players
                  if p.role in (sm.Role.SENSEI, sm.Role.BONSAI))

    await service._announce_night(bot, game)
    # Отдельное сообщение советов ушло Сёгуну.
    digest = [t for uid, t in bot.sent if uid == shogun.user_id]
    assert any("Советы мафии" in t for t in digest)
    assert service._advice_msg.get(CHAT) is not None

    # Ронин советует — Сёгун видит поимённо.
    await service.on_callback(bot, chat_id=CHAT, code="r",
                              arg=victim.seat, user_id=ronin.user_id)
    edited = [t for uid, _m, t in bot.edited if uid == shogun.user_id]
    assert any(f"Ронин #{ronin.seat} советует #{victim.seat}" in t
               for t in edited)

    # Ниндза советует — без имени (источник скрыт).
    await service.on_callback(bot, chat_id=CHAT, code="n",
                              arg=victim.seat, user_id=ninja.user_id)
    edited = [t for uid, _m, t in bot.edited if uid == shogun.user_id]
    assert any("источник неизвестен" in t for t in edited)
    assert not any(f"Ниндзя #{ninja.seat}" in t for t in edited)

    # Сёгун финализирует выбор жертвы — она уходит в resolve_night.
    await service.on_callback(bot, chat_id=CHAT, code="m",
                              arg=victim.seat, user_id=shogun.user_id)
    assert game.night[shogun.user_id].target == victim.seat
    assert game.night[shogun.user_id].kind is sm.NightKind.MAFIA


# --------------------------------------------------------------------------
# Приоритет 1: фаза обсуждения
# --------------------------------------------------------------------------

async def test_discuss_phase_closes_early_when_all_ready():
    service = make_service(discuss=30.0)
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "discuss"
    task = asyncio.create_task(service._discuss_step(bot, game))
    await asyncio.sleep(0.05)
    texts = [t for c, t in bot.sent if c == CHAT]
    assert any("Обсуждение" in t and "0/6" in t for t in texts)

    alive = list(sm.alive_players(game))
    for player in alive[:-1]:
        reply = await service.on_callback(bot, chat_id=CHAT, code="g",
                                          arg=0,
                                          user_id=player.user_id)
        assert "Готовы" in reply
    # Ещё не все — окно живёт.
    assert not task.done()
    await service.on_callback(bot, chat_id=CHAT, code="g", arg=0,
                              user_id=alive[-1].user_id)
    await asyncio.wait_for(task, timeout=2.0)
    assert game.discuss_ready == {p.user_id for p in alive}
    closed = [t for _c, _m, t in bot.edited if "завершено" in t]
    assert closed and "6/6" in closed[0]

    # Снятие готовности до закрытия.
    game2 = make_game(service, ROSTER)
    sm.begin_day(game2)
    game2.day_stage = "discuss"
    task2 = asyncio.create_task(service._discuss_step(bot, game2))
    await asyncio.sleep(0.05)
    uid = sm.alive_players(game2)[0].user_id
    await service.on_callback(bot, chat_id=CHAT, code="g", arg=0,
                              user_id=uid)
    reply = await service.on_callback(bot, chat_id=CHAT, code="g", arg=0,
                                      user_id=uid)
    assert "снята" in reply
    assert uid not in game2.discuss_ready
    task2.cancel()
    try:
        await task2
    except asyncio.CancelledError:
        pass


async def test_discuss_phase_closes_by_timer_without_votes():
    service = make_service(discuss=0.2)
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "discuss"
    await asyncio.wait_for(
        service._discuss_step(bot, game), timeout=2.0)
    closed = [t for _c, _m, t in bot.edited if "завершено" in t]
    assert closed and "0/6" in closed[0]


def test_status_shows_discuss_and_afk():
    service = make_service()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "discuss"
    game.afk.add(game.players[0].user_id)
    text = service.status_text(CHAT)
    assert "обсуждение" in text
    assert "AFK" in text and f"#{game.players[0].seat}" in text
    # Мёртвый в статусе — окно последнего слова видно.
    service._last_words[CHAT] = {"allowed": {1}, "used": set()}
    text = service.status_text(CHAT)
    assert "последнее слово" in text
    service._last_words.pop(CHAT, None)


# --------------------------------------------------------------------------
# Приоритет 1: последнее слово
# --------------------------------------------------------------------------

class FakeDeadMsg:
    """Сообщение в чате: только то, что нужно service.handle_dead_message."""

    def __init__(self, chat_id: int, user_id: int, text: str):
        self.chat = SimpleNamespace(id=chat_id, type="group")
        self.from_user = SimpleNamespace(id=user_id, is_bot=False)
        self.text = text
        self.deleted = False

    async def delete(self):
        self.deleted = True


async def test_last_words_record_then_block():
    service = make_service(last_words=0.3)
    bot = FakeBot()
    game = make_game(service, ROSTER)
    dead = game.players[0]
    dead.alive = False
    alive_uid = sm.alive_players(game)[0].user_id

    # Живой пишет — фильтр/handler его не трогает (guard в сервисе).
    alive_msg = FakeDeadMsg(CHAT, alive_uid, "я живой")
    await service.handle_dead_message(bot, alive_msg)
    assert not alive_msg.deleted

    # До окна — мёртвому молчать: удаление без репоста.
    early = FakeDeadMsg(CHAT, dead.user_id, "спам")
    await service.handle_dead_message(bot, early)
    assert early.deleted
    assert not any("Последнее слово" in t for c, t in bot.sent if c == CHAT)

    task = asyncio.create_task(
        service._last_words_window(bot, game, [dead.user_id]))
    await asyncio.sleep(0.05)
    assert CHAT in service._last_words
    assert any("Последнее слово" in t for c, t in bot.sent if c == CHAT)

    # В окне — одно сообщение репостится с префиксом.
    word = FakeDeadMsg(CHAT, dead.user_id, "прощайте, город")
    await service.handle_dead_message(bot, word)
    assert word.deleted
    reposts = [t for c, t in bot.sent if c == CHAT]
    assert any("Последнее слово" in t and "прощайте, город" in t
               for t in reposts)
    # Окно закрылось досрочно — все написали.
    await asyncio.wait_for(task, timeout=2.0)
    assert CHAT not in service._last_words

    # После окна — опять блок.
    late = FakeDeadMsg(CHAT, dead.user_id, "и ещё раз")
    await service.handle_dead_message(bot, late)
    assert late.deleted
    assert not any("и ещё раз" in t for c, t in bot.sent if c == CHAT)


# --------------------------------------------------------------------------
# Приоритет 2: /sm setup, /sm kick, /sm quick
# --------------------------------------------------------------------------

async def test_setup_six_blocks_start_until_six_join():
    service = make_service()
    bot = FakeBot()
    reply = await service.set_setup(bot, CHAT, 6)
    assert "6" in reply and "мафия 2" in reply

    await service.open_lobby(bot, CHAT, 3000, "Орг", None)
    for uid in range(3001, 3005):          # всего 5 — пресет не выполним
        await service.join(bot, CHAT, uid, f"I{uid}", None)
    reply = await service.start_now(bot, CHAT, 3000)
    game = service.get_game(CHAT)
    assert "ровно 6" in reply
    assert game.phase is sm.Phase.LOBBY    # старт отменён, набор жив
    assert any("стол настроен на 6" in t for c, t in bot.sent if c == CHAT)

    await service.join(bot, CHAT, 3005, "I3005", None)   # шестой
    reply = await service.start_now(bot, CHAT, 3000)
    assert "Игра запущена" in reply
    game = service.get_game(CHAT)
    maf = sum(1 for p in game.players if p.role in sm.MAFIA_ROLES)
    assert maf == 2                       # композиция пресета, не дефолт

    # Снятие пресета — команда off.
    service2 = make_service()
    bot2 = FakeBot()
    reply = await service2.set_setup(bot2, CHAT, 8)
    assert "8" in reply
    reply = await service2.set_setup(bot2, CHAT, None)
    assert "снята" in reply
    assert service2._setup.get(CHAT) is None


async def test_kick_removes_player_from_lobby():
    service = make_service()
    bot = FakeBot()
    await service.open_lobby(bot, CHAT, 3000, "Орг", "org_user")
    await service.join(bot, CHAT, 3001, "Игрок", "player1")
    await service.join(bot, CHAT, 3002, "Ещё", "player2")

    reply = await service.kick(bot, CHAT, 3001, "@player1")
    assert "организатор" in reply          # не-организатор не кикает

    reply = await service.kick(bot, CHAT, 3000, "@player1")
    assert "исключён" in reply
    game = service.get_game(CHAT)
    assert all(p.user_id != 3001 for p in game.players)

    assert "не найден" in await service.kick(bot, CHAT, 3000, "@ghost")
    reply = await service.kick(bot, CHAT, 3000, "@org_user")
    assert "нельзя" in reply
    # Только в наборе.
    sm.begin_night(game)
    assert "набора" in await service.kick(bot, CHAT, 3000, "@player2")


def test_quick_timings_scale_by_point_four():
    """Все окна ×0.4; набор — max(40, 90×0.4) = 40 сек."""
    service = SenseiMafiaService()
    tm = service._quick_timings
    assert tm.join == 40.0
    assert tm.night == 60.0
    assert tm.discuss == 24.0
    assert tm.vote == 24.0
    assert tm.veto == 10.0
    assert tm.monk == 45.0 * 0.4


async def test_quick_toggle_flows_into_game():
    service = make_service()
    bot = FakeBot()
    reply = await service.set_quick(bot, CHAT, True)
    assert "Быстрый режим включён" in reply
    assert str(int(service._quick_timings.night)) in reply
    await service.open_lobby(bot, CHAT, 3000, "Орг", None)
    game = service.get_game(CHAT)
    assert game.quick is True
    assert service._tm(game) is service._quick_timings
    assert any("Быстрый" in t for c, t in bot.sent if c == CHAT)

    reply = await service.set_quick(bot, CHAT, False)
    assert "выключен" in reply
    assert service.get_game(CHAT).quick is False
    assert service._tm(service.get_game(CHAT)) is service.timings


# --------------------------------------------------------------------------
# Приоритет 2: AFK
# --------------------------------------------------------------------------

async def test_night_afk_autoskip_partial(caplog):
    """Не сходили >2/3 ночи — автопропуск, день наступает, флаги в AFK."""
    import logging
    service = make_service(night=0.3)
    bot = FakeBot()
    caplog.set_level(logging.INFO)
    await service.open_lobby(bot, CHAT, 3000, "Орг", None)
    for uid in range(3001, 3006):
        await service.join(bot, CHAT, uid, f"I{uid}", None)
    await service.start_now(bot, CHAT, 3000)
    game = service.get_game(CHAT)
    await _wait_phase(game, sm.Phase.NIGHT)
    shogun = next(p for p in game.players if p.role is sm.Role.SHOGUN)
    victim = next(p for p in game.players if p.role is sm.Role.BONSAI)
    await service.on_callback(bot, chat_id=CHAT, code="m",
                              arg=victim.seat, user_id=shogun.user_id)
    # Остальные молчат → на 2/3 ночи фаза закрывается сама.
    await _wait_phase(game, sm.Phase.DAY, timeout=3.0)
    required = sm.night_required(game)
    assert shogun.user_id not in game.afk
    assert (required - {shogun.user_id}) <= game.afk
    assert any("night AFK" in r.getMessage() for r in caplog.records)
    assert not victim.alive                # убийство Сёгуна применилось


async def test_night_all_afk_stops_as_draw(caplog):
    import logging
    service = make_service(night=0.3)
    bot = FakeBot()
    caplog.set_level(logging.INFO)
    await service.open_lobby(bot, CHAT, 3000, "Орг", None)
    for uid in range(3001, 3006):
        await service.join(bot, CHAT, uid, f"I{uid}", None)
    await service.start_now(bot, CHAT, 3000)
    game = service.get_game(CHAT)
    await _wait_phase(game, sm.Phase.NIGHT)
    # Никто не действует вообще.
    await _wait_phase(game, sm.Phase.ENDED, timeout=3.0)
    assert game.winner is not None and game.winner.draw
    texts = [t for c, t in bot.sent if c == CHAT]
    assert any("Партия приостановлена" in t for t in texts)
    # Финал не врёт про пустой стол и не пишет статистику несыгранной партии.
    assert not any("За столом не осталось" in t for t in texts)
    assert any("all-AFK" in r.getMessage() for r in caplog.records)


async def test_vote_afk_flags_non_voters_without_stop():
    service = make_service(vote=0.3)
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "vote"
    alive = list(sm.alive_players(game))
    voter, target = alive[0], alive[1]
    await service.on_callback(bot, chat_id=CHAT, code="v",
                              arg=target.seat, user_id=voter.user_id)
    await asyncio.wait_for(service._vote_step(bot, game), timeout=2.0)
    # Голос есть — партия не останавливается, молчавшие в AFK.
    assert game.winner is None
    non_voters = {p.user_id for p in alive} - {voter.user_id}
    assert non_voters <= game.afk
    assert voter.user_id not in game.afk
    assert sm.tally_votes(game).counts


async def test_vote_zero_votes_all_afk_stops_as_draw():
    service = make_service(vote=0.3)
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "vote"
    stats_calls = []

    async def spy_stats(_game, _winners):
        stats_calls.append(1)

    service._record_stats = spy_stats
    await asyncio.wait_for(service._vote_step(bot, game), timeout=2.0)
    assert game.winner is not None and game.winner.draw
    assert "нет активности" in game.winner.note
    assert {p.user_id for p in sm.alive_players(game)} <= game.afk
    # Финал, как его делает _run: одно сообщение-остановка, без
    # «За столом не осталось» и без записи статистики (партия не сыграна).
    await service._finish(bot, game)
    texts = [t for c, t in bot.sent if c == CHAT]
    assert any("Партия приостановлена" in t for t in texts)
    assert not any("За столом не осталось" in t for t in texts)
    assert not stats_calls
    assert game.phase is sm.Phase.ENDED


# --------------------------------------------------------------------------
# QA-релиз: cancel завершённой партии, статус набора с пресетом/quick
# --------------------------------------------------------------------------

async def test_cancel_ended_game_rejected():
    """Партия уже завершена — /sm cancel отвечает, ничего не ломая."""
    service = make_service()
    bot = FakeBot()
    await service.open_lobby(bot, CHAT, 3000, "Орг", None)
    game = service.get_game(CHAT)
    game.phase = sm.Phase.ENDED          # партия сыграна, снимок удалён
    reply = await service.cancel_request(bot, CHAT, 3000)
    assert "уже завершена" in reply
    # Кнопка подтверждения со старого сообщения тоже не отменяет ничего.
    toast = await service.on_callback(bot, chat_id=CHAT, code="d", arg=1,
                                      user_id=3000)
    assert "уже завершена" in (toast or "")


def test_status_lobby_shows_setup_and_quick():
    service = make_service()
    game = make_game(service, ROSTER)
    game.phase = sm.Phase.LOBBY
    game.setup = 6
    game.quick = True
    service._games[CHAT] = game
    text = service.status_text(CHAT)
    assert "стол на 6" in text and "мафия 2" in text
    assert "быстрый" in text


# --------------------------------------------------------------------------
# Улучшения набора: живой отсчёт и решение по недобору
# --------------------------------------------------------------------------

async def test_lobby_countdown_ticks_live_in_window():
    """Окно набора перерисовывается с убывающим остатком (тик каждые
    _lobby_tick), а не висит с текстом момента открытия."""
    service = make_service(join=0.35)
    service._lobby_tick = 0.05
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            game = service.get_game(CHAT)
            if game is None or game.phase is sm.Phase.ENDED:
                break
            await asyncio.sleep(0.05)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.ENDED
        countdowns = [t for c, _m, t in bot.edited
                      if c == CHAT and "Набор закроется через" in t]
        assert len(countdowns) >= 2, countdowns   # тики были
        # Недобор: уведомление с кнопками и итоговое закрытие.
        assert any("Набор не набрался" in t
                   for c, t in bot.sent if c == CHAT)
        assert any("Набор закрыт" in t for c, _m, t in bot.edited
                   if c == CHAT)
    finally:
        await service.shutdown()


async def test_lobby_not_enough_organizer_can_extend():
    """Не набралось — организатор продлевает: окно открывается заново,
    уведомление снимается, не-организатор не может продлить."""
    service = make_service(join=0.1)
    service._lobby_tick = 0.05
    service._lobby_decide_seconds = 30.0   # ждём решения вручную
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        # Ждём появления уведомления о недоборе.
        prompt_id = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and prompt_id is None:
            prompt_id = service._lobby_prompt.get(CHAT)
            if prompt_id is None:
                await asyncio.sleep(0.02)
        assert prompt_id is not None, "уведомление о недоборе не пришло"
        texts = [t for c, t in bot.sent if c == CHAT]
        assert any("Набор не набрался" in t for t in texts)

        # Чужой игрок — отказ.
        toast = await service.on_callback(bot, chat_id=CHAT, code="x",
                                          arg=0, user_id=3001)
        assert "организатор" in (toast or "")
        assert CHAT not in service._lobby_decision

        # Организатор продлевает.
        toast = await service.on_callback(bot, chat_id=CHAT, code="x",
                                          arg=0, user_id=3000)
        assert "продлён" in (toast or "")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if not service._lobby_decision:
                break
            await asyncio.sleep(0.02)
        assert not service._lobby_decision          # решение потреблено
        assert service._lobby_prompt.get(CHAT) is None
        # Уведомление снято, окно снова тикает.
        edited = [t for c, _m, t in bot.edited if c == CHAT]
        assert any("Набор продлён" in t for t in edited)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.LOBBY
        start, dur = service._lobby_window[CHAT]
        assert dur >= 0.1 and time.time() - start < 5
    finally:
        await service.stop(bot, CHAT)


async def test_lobby_not_enough_organizer_can_close():
    service = make_service(join=0.1)
    service._lobby_tick = 0.05
    service._lobby_decide_seconds = 30.0
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        prompt_id = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and prompt_id is None:
            prompt_id = service._lobby_prompt.get(CHAT)
            if prompt_id is None:
                await asyncio.sleep(0.02)
        assert prompt_id is not None
        toast = await service.on_callback(bot, chat_id=CHAT, code="z",
                                          arg=0, user_id=3000)
        assert "закрывается" in (toast or "")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            game = service.get_game(CHAT)
            if game is None or game.phase is sm.Phase.ENDED:
                break
            await asyncio.sleep(0.02)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.ENDED
        edited = [t for c, _m, t in bot.edited if c == CHAT]
        assert any("закрыт организатором" in t for t in edited)
        assert any("Набор закрыт" in t for t in edited)
        assert CHAT not in service._lobby_prompt
    finally:
        await service.shutdown()


async def test_lobby_join_during_decision_starts_game():
    """Пока организатор думает, игроки могут добраться до минимума —
    партия стартует без его участия."""
    service = make_service(join=0.1)
    service._lobby_tick = 0.05
    service._lobby_decide_seconds = 30.0
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if service._lobby_prompt.get(CHAT) is not None:
                break
            await asyncio.sleep(0.02)
        assert service._lobby_prompt.get(CHAT) is not None
        for uid in range(3001, 3005):        # 1 + 4 = минимум (5)
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            game = service.get_game(CHAT)
            if game is not None and game.phase is sm.Phase.NIGHT:
                break
            await asyncio.sleep(0.02)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.NIGHT
        assert len(game.players) == 5
        assert service._lobby_prompt.get(CHAT) is None
        edited = [t for c, _m, t in bot.edited if c == CHAT]
        assert any("Достаточно игроков" in t for t in edited)
    finally:
        await service.shutdown()


async def test_lobby_status_shows_decision_state():
    service = make_service(join=0.1)
    service._lobby_decide_seconds = 30.0
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if service._lobby_prompt.get(CHAT) is not None:
                break
            await asyncio.sleep(0.02)
        assert service._lobby_prompt.get(CHAT) is not None
        text = service.status_text(CHAT)
        assert "не набралось — решение организатора" in text
        assert "осталось" not in text.split("Фаза:")[1].split("\n")[0]
    finally:
        await service.stop(bot, CHAT)


# --------------------------------------------------------------------------
# Перепроверка: урегулирование уведомления о недоборе и живой остаток
# обсуждения
# --------------------------------------------------------------------------

async def test_begin_settles_prompt_on_successful_start():
    """Старт в обход окна решения (/sm go, добор до MAX) снимает
    уведомление о недоборе — в чате не остаётся протухших кнопок."""
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        for uid in range(3001, 3005):
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        # Симулируем активное окно решения (промпт уже показан).
        prompt_id = await service._say(bot, CHAT, "🙅 Набор не набрался…",
                                       None)
        service._lobby_prompt[CHAT] = prompt_id
        reply = await service.start_now(bot, CHAT, 3000)
        assert "Игра запущена" in reply
        assert CHAT not in service._lobby_prompt
        edited = [t for c, _m, t in bot.edited if c == CHAT]
        assert any("Набор набран" in t for t in edited)
        game = service.get_game(CHAT)
        assert game is not None
        # Фазу NIGHT выставляет игровой цикл — дожидаемся.
        await _wait_phase(game, sm.Phase.NIGHT, timeout=3.0)
        assert game.phase is sm.Phase.NIGHT
    finally:
        await service.shutdown()


async def test_begin_settles_prompt_when_start_cancelled_by_setup():
    """Старт отменён пресетом — уведомление снимается текстом
    «набор продолжается», а не висит с кнопками решения."""
    service = make_service()
    bot = FakeBot()
    try:
        await service.set_setup(bot, CHAT, 6)
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        for uid in range(3001, 3005):          # 5 из 6 по пресету
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        prompt_id = await service._say(bot, CHAT, "🙅 Набор не набрался…",
                                       None)
        service._lobby_prompt[CHAT] = prompt_id
        reply = await service.start_now(bot, CHAT, 3000)
        assert "ровно 6" in reply
        assert CHAT not in service._lobby_prompt
        edited = [t for c, _m, t in bot.edited if c == CHAT]
        assert any("Набор продолжается" in t for t in edited)
        game = service.get_game(CHAT)
        assert game is not None and game.phase is sm.Phase.LOBBY
    finally:
        await service.stop(bot, CHAT)


async def test_discuss_message_ticks_remaining_time():
    """Окно обсуждения показывает живой остаток («осталось N сек»),
    обновляется тиками и при нажатии кнопки готовности."""
    service = make_service(discuss=0.35)
    service._discuss_tick = 0.05
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "discuss"
    task = asyncio.create_task(service._discuss_step(bot, game))
    await asyncio.sleep(0.12)
    # Кнопка готовности не теряет строку остатка.
    alive = list(sm.alive_players(game))
    await service.on_callback(bot, chat_id=CHAT, code="g", arg=0,
                              user_id=alive[0].user_id)
    edited = [t for c, _m, t in bot.edited
              if "Обсуждение" in t and "осталось" in t]
    assert len(edited) >= 2, edited             # тики были
    # Закрытие по таймеру — без строки остатка.
    await asyncio.wait_for(task, timeout=2.0)
    closed = [t for _c, _m, t in bot.edited if "завершено" in t]
    assert closed
    assert CHAT not in service._discuss_deadline


# --------------------------------------------------------------------------
# Удобство: живые таймеры голосования/Монаха, персональный статус,
# подсказка «минимум набран», счётчик для Ниндзы
# --------------------------------------------------------------------------

async def test_vote_ballot_ticks_remaining_time():
    """Бюллетень показывает живой остаток: тики и каждый голос обновляют
    «осталось N сек»; после закрытия строка исчезает."""
    service = make_service(vote=0.35)
    service._vote_tick = 0.05
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "vote"
    task = asyncio.create_task(service._vote_step(bot, game))
    await asyncio.sleep(0.12)
    alive = list(sm.alive_players(game))
    await service.on_callback(bot, chat_id=CHAT, code="v",
                              arg=alive[1].seat, user_id=alive[0].user_id)
    edited = [t for c, _m, t in bot.edited
              if "Голосование" in t and "осталось" in t]
    assert len(edited) >= 2, edited
    await asyncio.wait_for(task, timeout=2.0)
    closed = [t for _c, _m, t in bot.edited if "Итог голосования" in t]
    assert closed
    assert not any("осталось" in t for t in closed)
    assert CHAT not in service._vote_deadline


async def test_monk_prompt_ticks_remaining_and_closes():
    """ЛС Монаха: живой остаток «осталось ≈N сек», после окна —
    закрытие без кнопок."""
    service = make_service(monk=0.35)
    service._monk_tick = 0.05
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "monk"
    await asyncio.wait_for(service._monk_step(bot, game), timeout=2.0)
    dm_edits = [t for _u, _m, t in bot.edited
                if "Осталось" in t and "защита" in t.lower()]
    assert len(dm_edits) >= 2, dm_edits
    closed = [t for _u, _m, t in bot.edited if "Окно Монаха закрыто" in t]
    assert closed
    assert CHAT not in service._monk_msg


def test_status_for_user_shows_role_and_last_words_hint():
    """Статус из ЛС: своя роль и персональная подсказка последнего слова."""
    service = make_service()
    game = make_game(service, ROSTER)
    sm.begin_night(game)
    player = game.players[0]
    text = service.status_for_user(player.user_id)
    assert "Ваша роль" in text and f"#{player.seat}" in text

    # Мёртвый в окне последнего слова — actionable-подсказка с остатком.
    player.alive = False
    service._last_words[CHAT] = {
        "allowed": {player.user_id}, "used": set(),
        "deadline": time.monotonic() + 15.5,
    }
    text = service.status_for_user(player.user_id)
    assert "последнее слово" in text and "15" in text
    # Написал — подсказка исчезает.
    service._last_words[CHAT]["used"].add(player.user_id)
    text = service.status_for_user(player.user_id)
    assert "Можно написать последнее слово" not in text
    service._last_words.pop(CHAT, None)

    # Набор: роль ещё не выдана — своя позиция за столом.
    game.phase = sm.Phase.LOBBY
    player.role = None
    text = service.status_for_user(player.user_id)
    assert "Вы за столом" in text


async def test_lobby_text_min_hint_async():
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        game = service.get_game(CHAT)
        assert "Минимум набран" not in service._lobby_text(game)
        for uid in range(3001, 3005):
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        game = service.get_game(CHAT)
        assert "Минимум набран" in service._lobby_text(game)
    finally:
        await service.stop(bot, CHAT)


def test_ninja_prompt_shows_proposal_tally():
    """Ниндза видит счётчик предложений (обещание роли): голоса Сёгуна
    и ронинов в его ночной подсказке."""
    service = make_service()
    roles = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.NINJA,
             sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI]
    game = make_game(service, roles)
    sm.begin_night(game)
    ronin = next(p for p in game.players if p.role is sm.Role.RONIN)
    target = next(p for p in game.players if p.role is sm.Role.SENSEI)
    game.ronin_proposals[ronin.user_id] = target.seat
    ninja = next(p for p in game.players if p.role is sm.Role.NINJA)
    text, _kb = service._night_prompt(game, ninja)
    assert "Счётчик предложений" in text
    assert f"#{target.seat}" in text


# --------------------------------------------------------------------------
# Доделка интерфейса: кнопка «Новая партия» на финале, AFK в итогах
# --------------------------------------------------------------------------

async def test_finish_has_new_game_button_and_afk_line():
    """Финальное сообщение: строка AFK за партию и кнопка новой партии."""
    service = make_service()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    afk_player = game.players[5]
    game.afk.add(afk_player.user_id)
    town = [p.user_id for p in game.players
            if p.role not in sm.MAFIA_ROLES]
    game.winner = sm.WinnerInfo(alignment="town", winners=town,
                                town_won=True)
    await service._finish(bot, game)
    texts = [t for c, t in bot.sent if c == CHAT]
    finish = next(t for t in texts if "Победители" in t)
    assert "AFK за партию" in finish
    assert f"#{afk_player.seat}" in finish
    # Кнопка новой партии прикреплена к финальному сообщению.
    idx = next(i for i, (c, t) in enumerate(bot.sent)
               if c == CHAT and "Победители" in t)
    kb = bot.sent_markup[idx]
    assert kb is not None
    data = kb.inline_keyboard[0][0].callback_data
    assert data.endswith(":e:0")
    # Снимок удалён, игра завершена.
    assert game.phase is sm.Phase.ENDED


async def test_restart_lobby_guards_and_opens():
    """Кнопка новой партии: активную партию не трогает, завершённую
    заменяет свежим набором."""
    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        # Идёт набор — рестарт запрещён.
        reply = await service.restart_lobby(bot, CHAT, 3001,
                                            "Новый", "new_org")
        assert "ещё идёт" in reply
        # Партия завершена — свежий набор с новым организатором.
        game = service.get_game(CHAT)
        game.phase = sm.Phase.ENDED
        reply = await service.restart_lobby(bot, CHAT, 3001,
                                            "Новый", "new_org")
        assert "Набор на" in reply and "открыт" in reply
        game2 = service.get_game(CHAT)
        assert game2 is not game
        assert game2.phase is sm.Phase.LOBBY
        assert game2.started_by == 3001
    finally:
        await service.stop(bot, CHAT)


# --------------------------------------------------------------------------
# Лог-инцидент: окно набора — одно, закреплённое, правится на месте
# (позиционный вызов edit_message_text ломал правку в проде → спам re-post)
# --------------------------------------------------------------------------

async def test_lobby_window_edits_in_place_and_is_pinned():
    """Тик и джойн правят ОДНО закреплённое окно: новых сообщений нет."""
    service = make_service()
    bot = FakeBot()

    def chat_sends():
        return [t for c, t in bot.sent if c == CHAT]

    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        assert len(chat_sends()) == 1
        assert bot.pinned == [(CHAT, 1)]          # молча закреплено
        # Джойн: счётчик обновляется правкой (ЛС игроку не считаем),
        # без второй публикации окна.
        await service.join(bot, CHAT, 3001, "Игрок", None)
        assert len(chat_sends()) == 1
        # Тик: ещё одна правка того же message_id.
        await service._refresh_lobby(bot, service.get_game(CHAT))
        assert len(chat_sends()) == 1
        assert bot.edited[-1][1] == 1             # тот же id окна
        assert not bot.deleted                    # ничего не удалялось
    finally:
        await service.stop(bot, CHAT)
        # Закрытие набора снимает пин нашего окна.
        assert bot.unpinned and bot.unpinned[-1][0] == CHAT


async def test_lobby_fallback_deletes_old_window_before_repost():
    """Правка невозможна: старое окно УДАЛЯЕТСЯ, новое публикуется и
    закрепляется — окна не накапливаются (лог-инцидент 13.12)."""
    service = make_service()
    bot = BrokenEditBot()

    def chat_sends():
        return [t for c, t in bot.sent if c == CHAT]

    try:
        await service.open_lobby(bot, CHAT, 3000, "Орг", None)
        assert len(chat_sends()) == 1
        await service.join(bot, CHAT, 3001, "Игрок", None)
        # Старое окно удалено, новое отправлено и закреплено.
        assert bot.deleted == [(CHAT, 1)]
        assert len(chat_sends()) == 2
        fresh = service._lobby_msg[CHAT]
        assert fresh > 1
        assert bot.pinned == [(CHAT, 1), (CHAT, fresh)]
    finally:
        await service.stop(bot, CHAT)
