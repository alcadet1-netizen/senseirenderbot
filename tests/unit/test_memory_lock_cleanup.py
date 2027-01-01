"""Idle per-user locks must not accumulate for the life of the process.

On the 512 MB free instance the old plain dicts grew one lock per user
(or per economy key) forever and contributed to periodic OOM restarts.
Locks now live in a WeakValueDictionary (same pattern as the Dojo miner):
an entry survives exactly while some operation holds or waits for it.
"""
import asyncio
import gc
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.services.backup_service import SNAPSHOT_INTERVAL_SECONDS, BackupService
from src.services.daily_pet_service import DailyPetService
from src.services.daily_service import DailyService
from src.services.economy_service import EconomyService


def _fake_mongo():
    db = SimpleNamespace(
        users=object(), bank=object(), transactions=object(),
        daily_claims=object(), tickets=object(), duel_escrows=object())
    return SimpleNamespace(database=db)


def _assert_released(registry, get_lock):
    lock = get_lock()
    assert get_lock() is lock  # same live lock while referenced
    assert len(registry) == 1
    del lock
    gc.collect()
    assert len(registry) == 0  # idle lock evicted, memory does not grow


def test_daily_pet_lock_released_when_idle():
    svc = DailyPetService(_fake_mongo(), daily=SimpleNamespace(), hedgehog_gridfs=None)
    _assert_released(svc._locks, lambda: svc._user_lock(7))


def test_daily_lock_released_when_idle():
    svc = DailyService(_fake_mongo())
    _assert_released(svc._user_locks, lambda: svc._user_lock(7))


def test_economy_lock_released_when_idle():
    svc = EconomyService(_fake_mongo())
    _assert_released(svc._locks, lambda: svc._get_lock('katana_up:7'))


@pytest.mark.asyncio
async def test_same_user_operations_still_serialize():
    svc = DailyPetService(_fake_mongo(), daily=SimpleNamespace(), hedgehog_gridfs=None)
    order = []

    async def worker(name, hold):
        async with svc._user_lock(7):
            order.append(f'{name}-in')
            await asyncio.sleep(hold)
            order.append(f'{name}-out')

    await asyncio.gather(worker('a', 0.05), worker('b', 0))
    assert order == ['a-in', 'a-out', 'b-in', 'b-out']


# --------------------------------------------------------------------- backup

def test_fresh_wait_due_now_without_snapshot():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    assert BackupService._fresh_wait_seconds(None, now=now) == 0.0


def test_fresh_wait_due_now_when_stale():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    stale = now - timedelta(hours=25)
    assert BackupService._fresh_wait_seconds(stale, now=now) == 0.0


def test_fresh_wait_counts_down_from_fresh_snapshot():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    wait = BackupService._fresh_wait_seconds(now - timedelta(hours=1), now=now)
    assert wait == pytest.approx(23 * 3600, abs=60)


def test_fresh_wait_accepts_naive_utc_from_mongo():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    naive = (now - timedelta(hours=1)).replace(tzinfo=None)
    wait = BackupService._fresh_wait_seconds(naive, now=now)
    assert wait == pytest.approx(23 * 3600, abs=60)


def test_fresh_wait_future_timestamp_is_capped():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    wait = BackupService._fresh_wait_seconds(now + timedelta(hours=2), now=now)
    assert 0 < wait <= SNAPSHOT_INTERVAL_SECONDS
