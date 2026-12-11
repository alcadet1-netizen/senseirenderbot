"""Синкей-мафия: сервис — набор, ЛС, колбэки кнопок, таймеры."""

from __future__ import annotations

import asyncio

from src.domain import senseimafia as sm
from src.services.senseimafia_service import (
    SenseiMafiaService,
    Timings,
    help_text,
    rules_text,
)

CHAT = -1005550001


class FakeMessage:
    def __init__(self, message_id: int):
        self.message_id = message_id


class FakeBot:
    """Минимальный Bot: записывает отправленное, умеет падать для некоторых."""

    def __init__(self, fail_users=()):
        self.fail_users = set(fail_users)
        self.sent: list[tuple[int, str]] = []
        self.edited: list[tuple[int, int, str]] = []
        self._seq = 0

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id in self.fail_users:
            raise RuntimeError("chat not found")
        self._seq += 1
        self.sent.append((chat_id, text))
        return FakeMessage(self._seq)

    async def edit_message_text(self, text, chat_id, message_id, **kwargs):
        self.edited.append((chat_id, message_id, text))


def make_service(**timing) -> SenseiMafiaService:
    base = {"join": 3600.0, "night": 3600.0, "monk": 3600.0,
            "vote": 3600.0, "veto": 3600.0}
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
        assert any("Набор закрыт" in text for _, text in bot.sent)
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
