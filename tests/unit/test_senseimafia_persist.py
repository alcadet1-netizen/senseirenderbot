"""Синкей-мафия: снимки в Mongo, восстановление после рестарта, кэш топа.

Рамки free-tier: Render free засыпает и перезапускается — активная партия
не должна исчезать молча; Mongo M0 — каждый запрос «на вес золота».
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

from src.domain import senseimafia as sm
from src.services import senseimafia_service as svc_module
from src.services.senseimafia_service import SenseiMafiaService, Timings

CHAT = -1005550001
ROSTER = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI, sm.Role.SAMURAI,
          sm.Role.MONK, sm.Role.BONSAI]


# --------------------------------------------------------------------------
# Минимальные фейки
# --------------------------------------------------------------------------

class FakeMessage:
    def __init__(self, message_id: int):
        self.message_id = message_id


class FakeBot:
    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self._seq = 0

    async def send_message(self, chat_id, text, **kwargs):
        self._seq += 1
        self.sent.append((chat_id, text))
        return FakeMessage(self._seq)

    async def send_chat_action(self, chat_id, action, **kwargs):
        return True

    async def edit_message_text(self, text, chat_id, message_id, **kwargs):
        pass


class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def __aiter__(self):
        async def gen():
            for doc in self._docs:
                yield doc
        return gen()


class FakeSortCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *args, **kwargs):
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length):
        return self._docs


class FakeGamesCol:
    """Коллекция снимков: update_one/delete_one/find."""

    def __init__(self):
        self.docs: dict[int, dict] = {}

    async def update_one(self, flt, update, upsert=False):
        _id = flt["_id"]
        doc = self.docs.setdefault(_id, {"_id": _id})
        doc.update(update.get("$set", {}))
        return SimpleNamespace(matched_count=1, upserted_id=None)

    async def delete_one(self, flt):
        existed = self.docs.pop(flt["_id"], None)
        return SimpleNamespace(deleted_count=1 if existed else 0)

    def find(self, flt):
        wanted = flt.get("_id")
        docs = [dict(d) for d in self.docs.values()
                if wanted is None or d.get("_id") == wanted]
        return FakeCursor(docs)


class FakeStatsCol:
    def __init__(self, docs=(), fail=False):
        self._docs = list(docs)
        self.fail = fail
        self.find_calls = 0
        self.find_one_calls = 0

    def find(self, flt):
        self.find_calls += 1
        if self.fail:
            raise RuntimeError("mongo down")
        return FakeSortCursor(self._docs)

    async def find_one(self, flt):
        self.find_one_calls += 1
        if self.fail:
            raise RuntimeError("mongo down")
        _id = flt.get("_id")
        for doc in self._docs:
            if doc.get("_id") == _id:
                return dict(doc)
        return None


def make_service(**timing) -> SenseiMafiaService:
    base = {"join": 3600.0, "night": 3600.0, "monk": 3600.0,
            "vote": 3600.0, "veto": 3600.0,
            "discuss": 3600.0, "last_words": 0.05,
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


async def _wait(predicate, timeout=3.0):
    for _ in range(int(timeout / 0.01)):
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return predicate()


# --------------------------------------------------------------------------
# Сериализация
# --------------------------------------------------------------------------

def test_snapshot_round_trip_preserves_everything():
    service = make_service()
    game = make_game(service, ROSTER)
    sm.begin_night(game)
    samurai = next(p for p in game.players if p.role is sm.Role.SAMURAI)
    sensei = next(p for p in game.players if p.role is sm.Role.SENSEI)
    shogun = next(p for p in game.players if p.role is sm.Role.SHOGUN)
    ronin = next(p for p in game.players if p.role is sm.Role.RONIN)

    ok, _ = sm.submit_night(game, samurai.user_id, sm.NightKind.PROTECT,
                            shogun.seat)
    assert ok
    ok, _ = sm.submit_night(game, sensei.user_id, sm.NightKind.CHECK,
                            ronin.seat)
    assert ok
    game.ronin_proposals[ronin.user_id] = sensei.seat
    game.ninja_fake = 42
    game.hidden_seats = {2, 5}
    game.votes = {p.user_id: p.seat for p in game.players}
    game.monk_protected = 3
    game.check_log.append(sm.CheckEntry(
        cycle=1, checker_id=sensei.user_id, checker_name="P2",
        target_seat=ronin.seat, target_name="P1", shown="Ронин 🗡️"))
    sm.apply_lynch(game, game.players[-1].seat, rng=service._rng)
    game.day_stage = "vote"
    game.cycle = 3

    doc = sm.game_to_doc(game)
    assert doc["_id"] == CHAT
    # BSON не терпит нестроковых ключей — все карты обязаны быть str.
    assert all(isinstance(k, str) for k in doc["night"])
    assert all(isinstance(k, str) for k in doc["votes"])
    assert all(isinstance(k, str) for k in doc["ronin_proposals"])
    json.dumps(doc)  # снимок полностью сериализуем

    restored = sm.game_from_doc(doc)
    assert restored is not None
    assert restored.chat_id == game.chat_id
    assert restored.phase is sm.Phase.NIGHT
    assert restored.cycle == 3
    assert restored.day_stage == "vote"
    assert len(restored.players) == len(game.players)
    for orig, back in zip(game.players, restored.players, strict=True):
        assert back.user_id == orig.user_id
        assert back.alive == orig.alive
        assert back.shadow_used == orig.shadow_used
        assert back.vassal_visited == orig.vassal_visited
        assert back.monk_used == orig.monk_used
        assert back.self_protect_used == orig.self_protect_used
        assert back.veto_used == orig.veto_used
        assert (back.original_role == orig.original_role)
    assert restored.night == game.night
    assert restored.votes == game.votes
    assert restored.ronin_proposals == game.ronin_proposals
    assert restored.ninja_fake == game.ninja_fake
    assert restored.hidden_seats == game.hidden_seats
    assert restored.monk_protected == game.monk_protected
    assert restored.check_log == game.check_log
    assert restored.winner is None

    # Нечитаемый документ отбрасывается, а не роняет восстановление.
    assert sm.game_from_doc({"_id": CHAT}) is None
    assert sm.game_from_doc({"_id": CHAT, "players": []}) is None


def test_snapshot_serializes_winner_info():
    game = sm.create_game(CHAT, 1)
    sm.add_player(game, 1, "A", None)
    sm.add_player(game, 2, "B", None)
    sm.assign_roles(game, [sm.Role.SHOGUN, sm.Role.BONSAI])
    game.phase = sm.Phase.ENDED
    game.winner = sm.WinnerInfo(alignment="mafia", winners=[1],
                                town_won=False, mafia_won=True, draw=False)
    doc = sm.game_to_doc(game)
    back = sm.game_from_doc(doc)
    assert back is not None
    assert back.winner is not None
    assert back.winner.mafia_won is True
    assert back.winner.winners == [1]


# --------------------------------------------------------------------------
# Запись и удаление снимков
# --------------------------------------------------------------------------

async def test_open_lobby_saves_and_stop_deletes_snapshot():
    service = make_service()
    col = FakeGamesCol()
    service.games_col = col
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        assert CHAT in col.docs
        assert col.docs[CHAT]["phase"] == "lobby"
        assert col.docs[CHAT]["updated_at"] > 0

        await service.stop(bot, CHAT)
        assert CHAT not in col.docs
    finally:
        await service.shutdown()


async def test_night_action_is_snapshotted():
    service = make_service()
    col = FakeGamesCol()
    service.games_col = col
    bot = FakeBot()
    game = make_game(service, ROSTER)
    game.phase = sm.Phase.NIGHT
    game.cycle = 1
    try:
        samurai = next(p for p in game.players if p.role is sm.Role.SAMURAI)
        shogun = next(p for p in game.players if p.role is sm.Role.SHOGUN)
        await service._night_callback(bot, game, samurai.user_id,
                                      "p", shogun.seat, None)
        doc = col.docs[CHAT]
        assert str(samurai.user_id) in doc["night"]
        assert doc["night"][str(samurai.user_id)]["kind"] == "protect"
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# Восстановление после рестарта
# --------------------------------------------------------------------------

async def test_restore_resumes_active_night_game():
    col = FakeGamesCol()
    old = make_service()
    game = make_game(old, ROSTER)
    sm.begin_night(game)
    doc = sm.game_to_doc(game)
    doc["updated_at"] = time.time()
    col.docs[CHAT] = doc

    bot = FakeBot()
    service = make_service()
    service.games_col = col
    try:
        restored = await service.restore(bot)
        assert restored == 1
        resumed = service.get_game(CHAT)
        assert resumed is not None
        assert resumed.phase is sm.Phase.NIGHT
        assert any("восстановлена" in t for _, t in bot.sent)
        # Всем со способностями перевыпущены ночные подсказки.
        assert await _wait(lambda: any("Выберите" in t for _, t in bot.sent))
        assert CHAT in service._tasks
    finally:
        await service.shutdown()


async def test_restore_resumes_lobby_with_fresh_window():
    col = FakeGamesCol()
    game = sm.create_game(CHAT, 3000)
    sm.add_player(game, 3000, "Стартер", None)
    doc = sm.game_to_doc(game)
    doc["updated_at"] = time.time()
    col.docs[CHAT] = doc

    bot = FakeBot()
    service = make_service()
    service.games_col = col
    try:
        restored = await service.restore(bot)
        assert restored == 1
        assert service.get_game(CHAT) is not None
        assert any("Набор восстановлен" in t for _, t in bot.sent)
        assert CHAT in service._lobby_tasks
        assert not service._lobby_tasks[CHAT].done()
    finally:
        await service.shutdown()


async def test_restore_day_vote_stage_closes_and_lynches():
    """Рестарт посреди голосования: день возобновляется и доходит до приговора."""
    col = FakeGamesCol()
    old = make_service()
    game = make_game(old, ROSTER)
    game.phase = sm.Phase.DAY
    game.cycle = 1
    game.day_stage = "vote"
    victim = next(p for p in game.players if p.role is sm.Role.BONSAI)
    # Голоса уже стоят в снимке — все живые за Бонсая.
    game.votes = {p.user_id: victim.seat for p in game.players}
    doc = sm.game_to_doc(game)
    doc["updated_at"] = time.time()
    col.docs[CHAT] = doc

    bot = FakeBot()
    # Короткие таймеры: вето не ответит (окно сгорит), ночь не будет ждать.
    service = make_service(night=0.4, vote=0.4, veto=0.3, monk=0.3)
    service.games_col = col
    try:
        restored = await service.restore(bot)
        assert restored == 1
        texts = [t for _, t in bot.sent]
        # Голосование переоткрыто с сохранёнными голосами.
        assert await _wait(lambda: any("Голосование открыто" in t
                                       for t in [x for _, x in bot.sent]))
        # И доведено до приговора.
        assert await _wait(
            lambda: any("Казнён" in t for _, t in bot.sent), timeout=5.0)
        # Восстановленная партия — новый объект, а не исходный `game`.
        resumed = service.get_game(CHAT)
        lynched = next(p for p in resumed.players
                       if p.user_id == victim.user_id)
        assert not lynched.alive
        assert resumed.day_stage == ""  # день закрыт — дальше ночь
        del texts
    finally:
        await service.shutdown()


async def test_restore_drops_stale_and_ended_snapshots():
    col = FakeGamesCol()

    stale = sm.create_game(CHAT, 1)
    sm.add_player(stale, 1, "A", None)
    stale_doc = sm.game_to_doc(stale)
    stale_doc["updated_at"] = time.time() - 25 * 3600
    col.docs[CHAT] = stale_doc

    ended = sm.create_game(CHAT + 1, 1)
    sm.add_player(ended, 1, "A", None)
    ended.phase = sm.Phase.ENDED
    ended_doc = sm.game_to_doc(ended)
    ended_doc["updated_at"] = time.time()
    col.docs[CHAT + 1] = ended_doc

    service = make_service()
    service.games_col = col
    bot = FakeBot()
    try:
        restored = await service.restore(bot)
        assert restored == 0
        assert not col.docs  # оба снимка выброшены
    finally:
        await service.shutdown()


async def test_shutdown_keeps_snapshots_for_next_boot():
    """SIGTERM от Render: снимки переживают остановку — их поднимет restore."""
    service = make_service()
    col = FakeGamesCol()
    service.games_col = col
    bot = FakeBot()
    await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
    assert CHAT in col.docs
    await service.shutdown()
    assert CHAT in col.docs          # снимок цел
    assert service.get_game(CHAT) is None  # память очищена


# --------------------------------------------------------------------------
# Топ и статистика: экономия запросов к Mongo M0
# --------------------------------------------------------------------------

async def test_top_text_is_served_from_short_cache():
    stats = FakeStatsCol(docs=[
        {"_id": 1, "name": "A", "username": "", "wins": 5, "games": 7},
        {"_id": 2, "name": "B", "username": "b", "wins": 3, "games": 9},
    ])
    service = make_service()
    service.db = SimpleNamespace(senseimafia_stats=stats)
    first = await service.top_text()
    second = await service.top_text()
    assert first == second
    assert stats.find_calls == 1          # второй запрос отдан из кэша
    assert "5 побед" in first


async def test_top_text_does_not_cache_errors():
    stats = FakeStatsCol(fail=True)
    service = make_service()
    service.db = SimpleNamespace(senseimafia_stats=stats)
    assert "недоступна" in await service.top_text()
    assert "недоступна" in await service.top_text()
    assert stats.find_calls == 2          # сбой не кэшируется


async def test_record_stats_writes_one_bulk_roundtrip():
    class BulkDB:
        def __init__(self):
            self.calls: list[list] = []

        async def bulk_write(self, ops):
            self.calls.append(list(ops))

    db = BulkDB()
    service = make_service()
    service.db = SimpleNamespace(senseimafia_stats=db)
    game = make_game(service, ROSTER)
    winners = {game.players[0].user_id}
    await service._record_stats(game, winners)
    assert len(db.calls) == 1              # один round-trip на всю роспись
    assert len(db.calls[0]) == len(game.players)


# --------------------------------------------------------------------------
# Настройки фаз: тюнинг через env (Render Dashboard) без редеплоя
# --------------------------------------------------------------------------

def test_container_feeds_timings_from_settings(monkeypatch):
    from src.core.config import Settings
    from src.core.container import Container

    monkeypatch.setenv("SENSEIMAFIA_NIGHT_SECONDS", "42")
    settings = Settings(_env_file=None)
    container = Container(settings=settings, mongo_client=None)
    service = container.senseimafia_service
    assert service.timings.night == 42.0     # из env
    assert service.timings.join == 90.0      # дефолт не тронут


# --------------------------------------------------------------------------
# Отправка идёт через send_with_backoff (flood-окна Telegram)
# --------------------------------------------------------------------------

async def test_outgoing_helpers_route_through_backoff(monkeypatch):
    calls: list[str] = []
    real_backoff = svc_module.send_with_backoff

    async def spy(func, *args, **kwargs):
        calls.append(getattr(func, "__name__", "?"))
        return await real_backoff(func, *args, **kwargs)

    monkeypatch.setattr(svc_module, "send_with_backoff", spy)

    service = make_service()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        assert "send_message" in calls
        # ЛС при join тоже уходит через backoff.
        await service.join(bot, CHAT, 3001, "Игрок", None)
        assert calls.count("send_message") >= 2
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# Рестарт в окне вето: Даймё успевает ответить после перезапуска
# --------------------------------------------------------------------------

async def test_restore_veto_stage_daimyo_can_still_veto():
    col = FakeGamesCol()
    old = make_service()
    roles = [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.DAIMYO, sm.Role.SENSEI,
             sm.Role.SAMURAI, sm.Role.BONSAI]
    game = make_game(old, roles)
    game.phase = sm.Phase.DAY
    game.cycle = 1
    game.day_stage = "veto"
    victim = next(p for p in game.players if p.role is sm.Role.BONSAI)
    daimyo = next(p for p in game.players if p.role is sm.Role.DAIMYO)
    game.votes = {p.user_id: victim.seat for p in game.players}
    doc = sm.game_to_doc(game)
    doc["updated_at"] = time.time()
    col.docs[CHAT] = doc

    bot = FakeBot()
    service = make_service(veto=3600.0)  # ждём ответа Даймё
    service.games_col = col
    try:
        restored = await service.restore(bot)
        assert restored == 1
        # Свежий вопрос вето дошёл до Даймё.
        assert await _wait(lambda: any("Отменить результат" in t
                                       for _, t in bot.sent))
        reply = await service.on_callback(bot, chat_id=CHAT, code="t",
                                          arg=1, user_id=daimyo.user_id)
        assert "отменено" in reply
        assert await _wait(lambda: any("Даймё отменил" in t
                                       for _, t in bot.sent), timeout=5.0)
        resumed = service.get_game(CHAT)
        lynched = next(p for p in resumed.players
                       if p.user_id == victim.user_id)
        assert lynched.alive                     # казнь отменена
        assert resumed.day_stage == ""
        # После вето Даймё становится мирным жителем — ищем по исходной роли.
        resumed_daimyo = next(p for p in resumed.players
                              if p.original_role is sm.Role.DAIMYO)
        assert resumed_daimyo.veto_used          # вето израсходовано
        assert resumed_daimyo.role is not sm.Role.DAIMYO
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# Отказы не должны ронять игру (Mongo и чат могут быть недоступны)
# --------------------------------------------------------------------------

class BrokenGamesCol:
    async def update_one(self, *args, **kwargs):
        raise RuntimeError("mongo down")

    async def delete_one(self, *args, **kwargs):
        raise RuntimeError("mongo down")

    def find(self, flt):
        return FakeCursor([])


async def test_snapshot_write_failure_does_not_break_game():
    service = make_service()
    service.games_col = BrokenGamesCol()
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        assert service.get_game(CHAT) is not None
        reply = await service.join(bot, CHAT, 3001, "Игрок", None)
        assert "присоединились" in reply
        await service.stop(bot, CHAT)
        assert service.get_game(CHAT) is None
    finally:
        await service.shutdown()


class DeadBot(FakeBot):
    async def send_message(self, chat_id, text, **kwargs):
        raise RuntimeError("chat not found")


async def test_restore_send_failure_keeps_snapshot_unresumed():
    col = FakeGamesCol()
    game = sm.create_game(CHAT, 1)
    sm.add_player(game, 1, "A", None)
    game.phase = sm.Phase.NIGHT
    game.cycle = 1
    doc = sm.game_to_doc(game)
    doc["updated_at"] = time.time()
    col.docs[CHAT] = doc

    service = make_service()
    service.games_col = col
    try:
        restored = await service.restore(DeadBot())
        assert restored == 0
        assert service.get_game(CHAT) is None   # в память не тащим
        assert CHAT in col.docs                 # снимок ждёт retry/stale
    finally:
        await service.shutdown()


# --------------------------------------------------------------------------
# Удобство: /sm me, статус с этапом, текущий ход в подсказке ночи
# --------------------------------------------------------------------------

async def test_send_my_role_card_and_lobby_guard():
    service = make_service()
    bot = FakeBot()
    try:
        assert "не участвуете" in await service.send_my_role(bot, 999)

        await service.open_lobby(bot, CHAT, 3000, "Стартер", None)
        assert "роли раздаются" in await service.send_my_role(bot, 3000)

        for uid in range(3001, 3006):
            await service.join(bot, CHAT, uid, f"I{uid}", None)
        await service.start_now(bot, CHAT, 3000)
        game = service.get_game(CHAT)
        assert await _wait(lambda: game.phase is sm.Phase.NIGHT)

        target = game.players[2]
        reply = await service.send_my_role(bot, target.user_id)
        assert "отправлена в ЛС" in reply
        spec = sm.ROLE_SPECS[target.role]
        card_msgs = [t for uid, t in bot.sent if uid == target.user_id]
        assert any(spec.title in t for t in card_msgs)
        assert any("Сейчас: ночь" in t for t in card_msgs)
    finally:
        await service.shutdown()


def test_status_shows_phase_and_stage():
    service = make_service()
    game = make_game(service, ROSTER)
    assert "набор" in service.status_text(CHAT)

    game.phase = sm.Phase.NIGHT
    game.cycle = 2
    text = service.status_text(CHAT)
    assert "ночь 2" in text and "ждём ходы" in text

    game.phase = sm.Phase.DAY
    game.day_stage = "vote"
    text = service.status_text(CHAT)
    assert "день 2" in text and "голосование" in text
    # Статус из ЛС бота находит партию игрока без Mongo.
    uid = game.players[0].user_id
    assert "голосование" in service.status_for_user(uid)
    assert "нет" in service.status_for_user(424242)


def test_night_prompt_shows_current_choice():
    service = make_service()
    game = make_game(service, ROSTER)
    game.phase = sm.Phase.NIGHT
    game.cycle = 1
    samurai = next(p for p in game.players if p.role is sm.Role.SAMURAI)
    sensei = next(p for p in game.players if p.role is sm.Role.SENSEI)
    target = next(p for p in game.players if p is not samurai)

    ok, _ = sm.submit_night(game, samurai.user_id, sm.NightKind.PROTECT,
                            target.seat)
    assert ok
    prompt = service._night_prompt(game, samurai)
    assert prompt is not None
    assert "Ваш ход" in prompt[0] and f"#{target.seat}" in prompt[0]
    assert "можно изменить" in prompt[0]

    # У еще не сделавшего хода строки про выбор нет.
    other = service._night_prompt(game, sensei)
    assert other is not None
    assert "Ваш ход" not in other[0]


async def test_top_text_medals_for_podium():
    stats = FakeStatsCol(docs=[
        {"_id": 1, "name": "A", "username": "", "wins": 9, "games": 9},
        {"_id": 2, "name": "B", "username": "", "wins": 7, "games": 8},
        {"_id": 3, "name": "C", "username": "", "wins": 5, "games": 6},
        {"_id": 4, "name": "D", "username": "", "wins": 3, "games": 5},
    ])
    service = make_service()
    service.db = SimpleNamespace(senseimafia_stats=stats)
    text = await service.top_text()
    lines = text.split("\n")
    assert "🥇" in lines[1] and "tg://emoji?id=" in lines[1]
    assert "🥈" in lines[2] and "tg://emoji?id=" in lines[2]
    assert "🥉" in lines[3] and "tg://emoji?id=" in lines[3]
    assert lines[4].startswith("4.")              # с 4-го — обычные цифры


async def test_my_stats_text_personal_record():
    """Личная статистика: один find_one по _id, частая роль из счётчиков."""
    stats = FakeStatsCol(docs=[
        {"_id": 7, "name": "A", "username": "", "wins": 3, "games": 5,
         "roles": {"sensei": 3, "bonsai": 2}},
    ])
    service = make_service()
    service.db = SimpleNamespace(senseimafia_stats=stats)
    text = await service.my_stats_text(7)
    assert "Игр: <b>5</b>" in text and "Побед: <b>3</b>" in text
    assert "60%" in text
    assert "Сенсей" in text                    # частая роль
    assert stats.find_one_calls == 1           # ровно один индексный read

    assert "ни одной" in await service.my_stats_text(999)
    service.db = SimpleNamespace(
        senseimafia_stats=FakeStatsCol(fail=True))
    assert "недоступна" in await service.my_stats_text(7)
    service.db = None
    assert "недоступна" in await service.my_stats_text(7)


async def test_lobby_join_duration_survives_snapshot():
    """Кастомное окно (/sm 10) пишется в снимок и переживает рестарт."""
    service = make_service()
    col = FakeGamesCol()
    service.games_col = col
    bot = FakeBot()
    try:
        await service.open_lobby(bot, CHAT, 3000, "Стартер", None,
                                 join_seconds=600.0)
        assert col.docs[CHAT]["lobby_join"] == 600.0
    finally:
        await service.shutdown()

    # «Рестарт»: новый сервис поднимает набор из снимка со своим окном.
    restored_service = make_service()
    restored_service.games_col = col
    restored_bot = FakeBot()
    try:
        assert await restored_service.restore(restored_bot) == 1
        _started, duration = restored_service._lobby_window[CHAT]
        assert duration == 600.0
        assert any("10 мин" in t for _, t in restored_bot.sent)
        assert not restored_service._lobby_tasks[CHAT].done()
    finally:
        await restored_service.shutdown()


# --------------------------------------------------------------------------
# Приоритет 2: /sm cancel — снимок партии удаляется
# --------------------------------------------------------------------------

async def test_cancel_confirm_deletes_snapshot():
    service = make_service()
    service.games_col = FakeGamesCol()
    bot = FakeBot()
    await service.open_lobby(bot, CHAT, 3000, "Орг", "org_user")
    assert CHAT in service.games_col.docs

    # Кнопка подтверждения уходит в чат; отказ — партия живёт.
    reply = await service.cancel_request(bot, CHAT, 3000)
    assert "Подтвердите" in reply
    toast = await service.on_callback(bot, chat_id=CHAT, code="d", arg=0,
                                      user_id=3000)
    assert "оставлена" in (toast or "")
    assert CHAT in service.games_col.docs
    assert service.get_game(CHAT) is not None

    # Не-организатор не может подтвердить.
    toast = await service.on_callback(bot, chat_id=CHAT, code="d", arg=1,
                                      user_id=3001)
    assert "организатор" in (toast or "")
    assert CHAT in service.games_col.docs

    # Подтверждение: игра и снимок удалены, чат уведомлён.
    toast = await service.on_callback(bot, chat_id=CHAT, code="d", arg=1,
                                      user_id=3000)
    assert "отменена" in (toast or "")
    assert CHAT not in service.games_col.docs
    assert service.get_game(CHAT) is None
    assert any("Партия отменена" in t for c, t in bot.sent if c == CHAT)


# --------------------------------------------------------------------------
# Приоритет 3: снимки новых полей — тот же документ, без новых коллекций
# --------------------------------------------------------------------------

async def test_setup_quick_afk_ready_ride_same_document():
    """Свободный тариф: новые поля живут в существующем снимке,
    одна коллекция, один _id — новых индексов/запросов нет."""
    service = make_service()
    service.games_col = FakeGamesCol()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    game.setup = 6
    game.quick = True
    game.discuss_ready = {p.user_id for p in game.players[:2]}
    game.afk = {game.players[5].user_id}
    await service._save(game)

    assert set(service.games_col.docs) == {CHAT}
    doc = service.games_col.docs[CHAT]
    assert doc["setup"] == 6
    assert doc["quick"] is True
    assert len(doc["discuss_ready"]) == 2
    assert doc["afk"] == [game.players[5].user_id]
    # И обратно: restore (на свежем сервисе) видит новые поля.
    service2 = make_service()
    service2.games_col = service.games_col
    count = await service2.restore(bot)
    assert count == 1
    restored_game = service2.get_game(CHAT)
    assert restored_game.setup == 6
    assert restored_game.quick is True
    assert game.players[5].user_id in restored_game.afk
    assert len(restored_game.discuss_ready) == 2


async def test_restore_discuss_stage_and_ready_set():
    """Снимок в фазе обсуждения: рестарт возвращает ту же сцену."""
    service = make_service()
    service.games_col = FakeGamesCol()
    bot = FakeBot()
    game = make_game(service, ROSTER)
    sm.begin_day(game)
    game.day_stage = "discuss"
    ready = sm.alive_players(game)[:3]
    game.discuss_ready = {p.user_id for p in ready}
    await service._save(game)

    service2 = make_service()
    service2.games_col = service.games_col
    count = await service2.restore(bot)
    assert count == 1
    game2 = service2.get_game(CHAT)
    assert game2.phase is sm.Phase.DAY
    assert game2.day_stage == "discuss"
    assert game2.discuss_ready == {p.user_id for p in ready}
    # Игра продолжается с этого же этапа (без повторного набора).
    await asyncio.sleep(0.05)
    assert game2.day_stage == "discuss"


def test_free_tier_service_has_no_new_indexes_or_collections():
    """Снимки: только senseimafia_games, никаких create_index/count."""
    import inspect
    import re
    src = inspect.getsource(svc_module)
    assert "create_index" not in src
    assert "count_documents" not in src
    db_refs = (set(re.findall(r"self\.db\.(\w+)", src))
               | set(re.findall(r'getattr\(self\.db, "(\w+)"', src)))
    # Две существующие коллекции и ни одной новой.
    assert db_refs == {"senseimafia_games", "senseimafia_stats"}


def test_winner_note_round_trips_in_snapshot():
    """AFK-остановка (WinnerInfo.note) переживает снимок и restore."""
    service = make_service()
    game = make_game(service, ROSTER)
    game.winner = sm.WinnerInfo(
        alignment=None, winners=[], draw=True,
        note="Партия приостановлена: нет активности. Ничья.")
    doc = sm.game_to_doc(game)
    restored = sm.game_from_doc(doc)
    assert restored is not None
    assert restored.winner is not None
    assert restored.winner.draw
    assert "нет активности" in restored.winner.note
