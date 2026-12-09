"""🎄 /senseibossny «Дед Хэшблейд»: куранты, случайные дары, анимация."""
import copy
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest

from src.core.constants import (
    BOSSNY_BOSS_ID,
    BOSSNY_CHIME_STEPS,
    BOSSNY_MIDNIGHT_CHESTS,
    BOSSES,
)


@pytest.fixture
def rng_controllable(monkeypatch):
    """Стабильный RNG: random()=0.5 (без уворотов) и без 30-минутного кулдауна."""
    monkeypatch.setattr("src.services.boss_service.random.random", lambda: 0.5)
    monkeypatch.setattr("src.services.boss_service.BOSS_COOLDOWN_MINUTES", 0)
    return monkeypatch


def make_boss_service():
    from src.services.boss_service import BossService

    mongo = NS(database=NS(
        boss_state=AsyncMock(),
        boss_ult_cooldowns=AsyncMock(),
        boss_settings=AsyncMock(),
    ))
    mongo.database.boss_state.find_one = AsyncMock(return_value=None)
    mongo.database.boss_state.update_one = AsyncMock()
    return BossService(mongo)


def seasonal_state(**overrides):
    state = {
        "_id": "boss_state", "boss_id": BOSSNY_BOSS_ID, "battle_id": "btl1",
        "hp": 1_000_000, "max_hp": 1_000_000, "shield": 0, "max_shield": 0,
        "break_until": 0.0, "start_time": time.time(), "deadline": None,
        "intro": "привет", "hits": {}, "cooldowns": {}, "battle_log": [],
        "combo_count": 0, "last_combo_time": 0.0, "weakness_until": 0.0,
        "is_dead": False, "is_expired": False, "seasonal": True,
        "ny_chimes": 0, "ny_chimes_total": 0,
    }
    state.update(overrides)
    return state


def seasonal_hits(hp=1_000_000):
    """Живое состояние боя: update_one($set) мутирует doc, find_one отдаёт копию."""
    doc = seasonal_state(hp=hp)

    async def find_one(query, **kwargs):
        return copy.deepcopy(doc)

    async def update_one(query, changes, upsert=False, **kwargs):
        for key, value in changes.get('$set', {}).items():
            doc[key] = value
        return NS(matched_count=1)

    return doc, find_one, update_one


# ------------------------------------------------------------------ конфиг

def test_ded_hashblade_is_seasonal_and_not_in_random_pool():
    cfg = BOSSES[BOSSNY_BOSS_ID]
    assert cfg['seasonal'] is True and cfg['seasonal']
    assert 'Дед Хэшблейд' in cfg['name']
    from src.bot.handlers.boss_commands import random_boss_for_battle
    with patch('src.bot.handlers.boss_commands.random.choice',
               side_effect=lambda seq: list(seq)) as choice:
        random_boss_for_battle()
        pool = choice.call_args[0][0]
    assert BOSSNY_BOSS_ID not in pool and 'satoshi' in pool


def test_editor_picker_excludes_seasonal():
    from src.domain.boss.resources import get_boss_list_keyboard
    texts = [btn.text for row in get_boss_list_keyboard().inline_keyboard for btn in row]
    assert not any('Дед Хэшблейд' in t for t in texts)
    assert any('Сатоси' in t or 'Бестия' in t for t in texts)


def test_animation_media_detection():
    from src.bot.handlers.boss_commands import _is_animation_media
    assert _is_animation_media('src/infra/storage/bosses/ded_hashblade/ded_hashblade.gif')
    assert _is_animation_media('x.MP4')
    assert not _is_animation_media('bosses/satoshi/photo.jpg')


# -------------------------------------------------------- бой и куранты

@pytest.mark.asyncio
async def test_start_boss_seeds_seasonal_fields():
    service = make_boss_service()
    state = await service.start_boss(BOSSNY_BOSS_ID, duration_hours=1)
    assert state['seasonal'] is True
    assert state['ny_chimes'] == 0 and state['ny_chimes_total'] == 0


@pytest.mark.asyncio
async def test_twelve_hits_strike_midnight_and_freeze_the_boss(rng_controllable):
    service = make_boss_service()
    doc, find_one, update_one = seasonal_hits()
    service.boss_state.find_one = find_one
    service.boss_state.update_one = update_one
    last = None
    for _ in range(BOSSNY_CHIME_STEPS):
        last = await service.attack_boss(7, 'Игрок', 10)
    assert last.event == 'ny_midnight'
    assert doc['ny_chimes'] == 0                       # счётчик сброшен
    assert doc['ny_chimes_total'] == BOSSNY_CHIME_STEPS
    assert doc['weakness_until'] >= time.time() + 25   # заморозка ×2
    # 13-й удар — обычный: куранты идут заново, полночь не дублируется
    again = await service.attack_boss(7, 'Игрок', 10)
    assert again.event != 'ny_midnight' and doc['ny_chimes'] == 1


@pytest.mark.asyncio
async def test_midnight_defers_when_event_slot_busy(rng_controllable):
    service = make_boss_service()
    # Щит 12: на 12-м ударе одновременно копится 12-я куранта и ломается
    # щит (event='break_started'). Слот события занят — полночь ждёт,
    # счётчик не сбрасывается, и Новый год бьёт на следующем ударе.
    doc, find_one, update_one = seasonal_hits()
    doc['shield'] = 12
    doc['max_shield'] = 12
    doc['break_until'] = 0.0
    service.boss_state.find_one = find_one
    service.boss_state.update_one = update_one
    last = None
    for _ in range(BOSSNY_CHIME_STEPS):
        last = await service.attack_boss(7, 'Игрок', 10)
    assert last.event == 'break_started'
    assert doc['ny_chimes'] == BOSSNY_CHIME_STEPS      # копится сверх порога
    assert doc['weakness_until'] == 0.0                # заморозки ещё не было
    final = await service.attack_boss(7, 'Игрок', 10)  # слот свободен
    assert final.event == 'ny_midnight'
    assert doc['ny_chimes'] == 0


# ---------------------------------------------------------------- карточка

def test_card_shows_chimes_and_freeze_for_seasonal():
    from src.bot.presenters.boss_presenter import BossPresenter
    now = time.time()
    state = seasonal_state(hp=6000, max_hp=12000, ny_chimes=7,
                           weakness_until=now + 20)
    caption = BossPresenter.render_boss_caption(state)
    assert 'Куранты: <b>7/12</b>' in caption
    assert 'Бой курантов · урон ×2' in caption
    assert 'Сундуки (1–3)' in caption
    # обычный босс — прежний текст
    plain = seasonal_state(boss_id='satoshi', hp=6000, max_hp=22000,
                           seasonal=False, ny_chimes=0, ny_chimes_total=0,
                           weakness_until=now + 20)
    caption = BossPresenter.render_boss_caption(plain)
    assert 'Куранты' not in caption and 'Уязвимость · урон ×2' in caption


# ------------------------------------------------------------ GIF-карточка

@pytest.mark.asyncio
async def test_boss_animation_uses_file_id_cache():
    from src.bot.handlers.boss_commands import _send_boss_animation

    class Cache:
        def __init__(self):
            self.docs, self.upserts = {}, []

        async def find_one(self, query, **kw):
            return self.docs.get(query.get('_id'))

        async def update_one(self, query, changes, upsert=False, **kw):
            self.upserts.append(query['_id'])
            self.docs[query['_id']] = dict(changes.get('$set', {}))
            return NS(matched_count=1)

    cache = Cache()
    container = NS(mongo_client=NS(database=NS(boss_media=cache)))
    bot = NS(send_animation=AsyncMock(return_value=NS(animation=NS(file_id='aid'))))
    keyboard = NS()

    msg = await _send_boss_animation(bot, -100, BOSSNY_BOSS_ID, 'a.gif', 'cap', keyboard, container)
    assert getattr(msg.animation, 'file_id') == 'aid'
    assert cache.docs[BOSSNY_BOSS_ID]['file_id'] == 'aid'
    first_upload = bot.send_animation.call_args.kwargs['animation']
    assert not isinstance(first_upload, str)  # FSInputFile — реальная заливка

    # второй запуск: file_id из кэша, тяжёлая заливка не повторяется
    await _send_boss_animation(bot, -100, BOSSNY_BOSS_ID, 'a.gif', 'cap', keyboard, container)
    assert bot.send_animation.call_args.kwargs['animation'] == 'aid'
    assert len(cache.upserts) == 1

    # протухший file_id — откат к заливке файла
    bot.send_animation = AsyncMock(side_effect=[Exception('stale'), NS(animation=NS(file_id='aid2'))])
    await _send_boss_animation(bot, -100, BOSSNY_BOSS_ID, 'a.gif', 'cap', keyboard, container)
    assert cache.docs[BOSSNY_BOSS_ID]['file_id'] == 'aid2'


# ---------------------------------------------------------------- дары

class Collection:
    """Минимальный атомарный фейк Mongo-коллекции."""

    def __init__(self, docs=()):
        self.docs = {d.get('_id', d.get('id')): copy.deepcopy(d) for d in docs}

    def matches(self, doc, query):
        for key, value in query.items():
            actual = doc.get(key)
            if isinstance(value, dict) and any(k.startswith('$') for k in value):
                if '$ne' in value and actual == value['$ne']:
                    return False
                if '$gte' in value and (actual is None or actual < value['$gte']):
                    return False
            elif actual != value:
                return False
        return True

    def _find(self, query):
        return next((d for d in self.docs.values() if self.matches(d, query)), None)

    async def find_one(self, query, **kw):
        return copy.deepcopy(self._find(query))

    async def update_one(self, query, changes, upsert=False, **kw):
        doc = self._find(query)
        if doc is None:
            if not upsert:
                return NS(matched_count=0)
            doc = {k: v for k, v in query.items() if not isinstance(v, dict)}
            self.docs[doc.get('_id', doc.get('id', len(self.docs)))] = doc
        for key, val in changes.get('$inc', {}).items():
            doc[key] = doc.get(key, 0) + val
        for key, val in changes.get('$set', {}).items():
            doc[key] = val
        return NS(matched_count=1)

    async def insert_one(self, doc, **kw):
        self.docs[doc['_id']] = copy.deepcopy(doc)


def make_container(user_id=7):
    db = NS(
        users=Collection([{'_id': user_id, 'id': user_id, 'coins': 0, 'username': 'u'}]),
        bank=Collection([{'_id': 'single', 'coins': 10_000}]),
        transactions=Collection(),
        dojo_daily=Collection(),
        dojo_admin_chest_grants=Collection(),
        boss_media=Collection(),
        paid_pet_orders=Collection(),
        paid_pet_payments=Collection(),
        paid_pet_days=Collection(),
    )
    return NS(mongo_client=NS(database=db)), db


@pytest.fixture
def fake_transactions(monkeypatch):
    """Снапшот-откат вместо реальной Mongo-транзакции (как в dojo-тестах)."""
    import asyncio

    lock = asyncio.Lock()

    async def tx(mongo, callback):
        collections = [mongo.database.users, mongo.database.bank,
                       mongo.database.transactions, mongo.database.dojo_daily,
                       mongo.database.dojo_admin_chest_grants]
        snapshots = [copy.deepcopy(c.docs) for c in collections]
        try:
            return await callback('session')
        except BaseException:
            for collection, saved in zip(collections, snapshots):
                collection.docs = saved
            raise

    monkeypatch.setattr('src.services.dojo_daily_service.transaction', tx)
    monkeypatch.setattr('src.services.paid_hedgehog_service.PaidHedgehogService.transaction',
                        lambda self, callback: tx(NS(database=self.db), callback))


@pytest.fixture
def always_lucky(monkeypatch):
    monkeypatch.setattr('src.services.bossny_service.random.random', lambda: 0.0)
    monkeypatch.setattr('src.services.bossny_service.random.randint',
                        lambda a, b: a)  # 1 сундук, +50 Coin
    monkeypatch.setattr('src.services.bossny_service.random.choice',
                        lambda seq: seq[0])


@pytest.mark.asyncio
async def test_hit_extras_grant_chests_and_coin_bonus(fake_transactions, always_lucky):
    from src.services.bossny_service import apply_hit_extras

    container, db = make_container()
    lines = await apply_hit_extras(container, seasonal_state(), 7, hit_count=1)
    assert len(lines) == 2
    assert '1 сундук' in lines[0] and 'CHANCE' in lines[0]
    assert '+50 Coin' in lines[1]
    assert db.dojo_daily.docs[7]['chests'] == 1
    assert db.users.docs[7]['coins'] == 50
    assert db.bank.docs['single']['coins'] == 10_000 - 50
    assert 'bossny:btl1:7:1:chest' in db.dojo_admin_chest_grants.docs
    assert db.transactions.docs['bossny:btl1:7:1:coin']['tx_type'] == 'bossny_bonus'


@pytest.mark.asyncio
async def test_hit_extras_are_idempotent_per_hit(fake_transactions, always_lucky):
    from src.services.bossny_service import apply_hit_extras

    container, db = make_container()
    state = seasonal_state()
    await apply_hit_extras(container, state, 7, hit_count=1)
    # Повторная обработка того же удара не выдаёт дважды:
    await apply_hit_extras(container, state, 7, hit_count=1)
    assert db.dojo_daily.docs[7]['chests'] == 1
    assert db.users.docs[7]['coins'] == 50
    # Новый удар — новые подарки (ключ другой):
    await apply_hit_extras(container, state, 7, hit_count=2)
    assert db.dojo_daily.docs[7]['chests'] == 2
    assert db.users.docs[7]['coins'] == 100


@pytest.mark.asyncio
async def test_hit_extras_skip_without_bank_or_profile(fake_transactions, always_lucky):
    from src.services.bossny_service import apply_hit_extras

    container, db = make_container()
    db.bank.docs['single']['coins'] = 10  # банк пуст — Coin-бонус не выдумываем
    lines = await apply_hit_extras(container, seasonal_state(), 7, 1)
    assert any('Coin' in line for line in lines) is False
    assert any('сундук' in line for line in lines)  # сундуки от банка не зависят

    lines = await apply_hit_extras(container, seasonal_state(), 404, 1)  # нет профиля
    assert any('сундук' in line for line in lines) is False


@pytest.mark.asyncio
async def test_hit_extras_ignore_regular_boss(fake_transactions):
    from src.services.bossny_service import apply_hit_extras

    container, _ = make_container()
    state = seasonal_state(seasonal=False)
    state.pop('seasonal')
    assert await apply_hit_extras(container, state, 7, 1) == []


@pytest.mark.asyncio
async def test_midnight_gift_is_guaranteed_and_themed(fake_transactions):
    from src.services.bossny_service import grant_midnight_gift

    container, db = make_container()
    lines = await grant_midnight_gift(container, seasonal_state(), 7, 12)
    assert len(lines) == 1
    assert 'БОЙ КУРАНТОВ' in lines[0] and 'урон ×2' in lines[0]
    assert f'+{BOSSNY_MIDNIGHT_CHESTS} сундуков' in lines[0]
    assert db.dojo_daily.docs[7]['chests'] == BOSSNY_MIDNIGHT_CHESTS


def test_russian_chest_pluralization():
    from src.services.bossny_service import chest_word
    assert chest_word(1) == 'сундук'
    assert chest_word(2) == 'сундука' and chest_word(3) == 'сундука'
    assert chest_word(5) == 'сундуков' and chest_word(11) == 'сундуков'
    assert chest_word(12) == 'сундуков' and chest_word(21) == 'сундук'
