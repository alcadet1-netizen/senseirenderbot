"""Синкей-мафия: сервис — набор, ЛС, колбэки кнопок, таймеры."""

from __future__ import annotations

import asyncio
import time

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
        self.edited: list[tuple[int, int, str]] = []
        self.edited_markup: list = []   # reply_markup каждой правки
        self._seq = 0

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id in self.fail_users:
            raise RuntimeError("chat not found")
        self._seq += 1
        self.sent.append((chat_id, text))
        return FakeMessage(self._seq)

    async def send_chat_action(self, chat_id, action, **kwargs):
        if chat_id in self.fail_users:
            raise _forbidden(chat_id)
        return True

    async def edit_message_text(self, text, chat_id, message_id, **kwargs):
        self.edited.append((chat_id, message_id, text))
        self.edited_markup.append(kwargs.get("reply_markup"))


def make_service(**timing) -> SenseiMafiaService:
    base = {"join": 3600.0, "night": 3600.0, "monk": 3600.0,
            "vote": 3600.0, "veto": 3600.0,
            # грейс-паузы в тестах выключены: раннее закрытие мгновенно
            "night_grace": 0.0, "vote_grace": 0.0}
    base.update(timing)
    return SenseiMafiaService(timings=Timings(**base))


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
    """Сквозной прогон: ночь с убийством, день с голосованием, финал."""
    service = make_service(night=0.5, monk=0.5, vote=0.5, veto=0.5)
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

        # --- День: Монах защищает Сёгуна, город вешает Сенсея ---
        await _wait_phase(game, sm.Phase.DAY)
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
        labels = [b.text for row in service._join_kb(CHAT).inline_keyboard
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

    async def edit_message_text(self, text, chat_id, message_id, **kwargs):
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

    assert resolve_sm_args(["10"]) == ("start", 10, None)
    assert resolve_sm_args(["start", "5"]) == ("start", 5, None)
    assert resolve_sm_args(["старт", "30"]) == ("start", 30, None)
    assert resolve_sm_args(["join"]) == ("join", None, None)
    assert resolve_sm_args(["start"]) == ("start", None, None)
    assert resolve_sm_args([]) == ("", None, None)

    for bad in (["0"], ["61"], ["start", "0"], ["start", "999"]):
        action, minutes, error = resolve_sm_args(bad)
        assert (action, minutes) == ("", None) and error
    action, minutes, error = resolve_sm_args(["start", "abc"])
    assert (action, minutes) == ("", None) and "минут" in error
