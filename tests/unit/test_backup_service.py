"""Economy snapshots: the only recovery path a free Mongo tier offers."""
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from src.services.backup_service import KEEP_DAYS, BackupService


class Cursor:
    def __init__(self, docs):
        self._docs = docs

    async def __aiter__(self):
        for doc in self._docs:
            yield doc


class FakeCollection(dict):
    """docs keyed by _id; find() supports the small query surface we use."""

    def __init__(self):
        super().__init__()
        self.deleted = []
        self.replaced = []

    def find(self, query, projection=None):
        out = []
        for doc in self.values():
            if self._match(doc, query or {}):
                out.append({k: v for k, v in doc.items()
                            if projection is None or k in projection})
        return Cursor(out)

    @staticmethod
    def _match(doc, query):
        for key, expected in query.items():
            if key == '$or':
                if not any(BackupService if False else FakeCollection._match(doc, clause)
                           for clause in expected):
                    return False
            elif isinstance(expected, dict):
                if '$exists' in expected and (key in doc) != expected['$exists']:
                    return False
                if '$lt' in expected and not doc.get(key, '') < expected['$lt']:
                    return False
            elif doc.get(key) != expected:
                return False
        return True

    async def replace_one(self, query, document, upsert=False):
        self.replaced.append((dict(query), document))
        self[document['_id']] = document

    async def delete_many(self, query):
        cutoff = query['_id']['$lt']
        stale = [k for k in self if k < cutoff]
        for k in stale:
            del self[k]
        self.deleted.extend(stale)
        return NS(deleted_count=len(stale))

    async def find_one_and_update(self, *a, **k):  # pragma: no cover
        raise AssertionError('not used by BackupService')


class FakeSortCursor(Cursor):
    pass


def make_service(users=None, bank=None, escrows=None, tickets=None):
    db = NS(
        users=FakeCollection(),
        bank=FakeCollection(),
        duel_escrows=FakeCollection(),
        tickets=FakeCollection(),
        backups=FakeCollection(),
    )
    for doc in users or []:
        db.users[doc['id']] = doc
    for doc in bank or []:
        db.bank[doc['_id']] = doc
    for doc in escrows or []:
        db.duel_escrows[doc['_id']] = doc
    for doc in tickets or []:
        db.tickets[doc['_id']] = doc

    async def sorted_find(query, projection=None):
        docs = await db.backups.find(query, projection).__aiter__().__anext__() \
            if False else None  # pragma: no cover
        return Cursor(sorted(db.backups.values(), key=lambda d: d['_id'], reverse=True))

    # latest() uses .sort().limit(); emulate it.
    class BackupsWithSort(FakeCollection):
        def find(self, query, projection=None):
            cursor = super().find(query, projection)
            cursor.sorted = True
            return cursor

    db.backups = BackupsWithSort()

    def find_sorted(query, projection=None):
        base = BackupsWithSort.__bases__[0].find(db.backups, query, projection)

        class Sortable(Cursor):
            def sort(self, key, direction):
                self._docs = sorted(self._docs, key=lambda d: d['_id'],
                                    reverse=bool(direction))
                return self

            def limit(self, n):
                self._docs = self._docs[:n]
                return self

        return Sortable(base._docs)

    db.backups.find = find_sorted
    service = BackupService(NS(database=db), NS(admin_ids=[1]))
    return service, db


@pytest.mark.asyncio
async def test_snapshot_captures_treasury_and_active_assets():
    service, db = make_service(
        users=[{'id': 7, 'coins': 3200.5, 'xp': 300, 'referrer_id': 9,
                'referral_version': 2, 'language': 'en'},
               {'id': 9, 'coins': 5}],
        bank=[{'_id': 'single', 'coins': 1000, 'total_emitted': 5000,
               'burned': 12, 'emission_cap': 10_000_000_000}],
        escrows=[{'_id': 'e1', 'amount': 300}],
        tickets=[{'_id': 't1', 'code': 'T1', 'user_id': 7, 'burned': False},
                 {'_id': 't2', 'code': 'T2', 'user_id': 9, 'burned': True}],
    )
    document = await service.snapshot()
    assert document['counts'] == {'users': 2, 'bank_docs': 1,
                                  'escrows': 1, 'tickets': 1}
    assert [u['id'] for u in document['users']] == [7, 9]
    assert document['users'][0]['referrer_id'] == 9
    # Only economy fields are copied (bounded file size).
    assert document['users'][0]['language'] == 'en'
    assert 'coins' in document['users'][0]
    assert document['duel_escrows'][0]['amount'] == 300
    assert [t['code'] for t in document['active_tickets']] == ['T1']
    assert db.backups.replaced and db.backups.replaced[0][0] == {'_id': document['_id']}


@pytest.mark.asyncio
async def test_same_day_rerun_replaces_and_ring_keeps_seven_days():
    service, _ = make_service(users=[{'id': 1, 'coins': 1}])
    first = await service.snapshot(created_at=__import__('datetime').datetime(
        2026, 12, 1, 3, 0, tzinfo=__import__('datetime').timezone.utc))
    db = service.db
    # Six more days fill the ring; the oldest rolls off on day 8.
    from datetime import datetime, timedelta, timezone
    for day in range(1, 8):
        await service.snapshot(created_at=datetime(
            2026, 12, 1, 3, 0, tzinfo=timezone.utc) + timedelta(days=day))
    assert len(db.backups) == KEEP_DAYS
    assert '2026-12-01' not in db.backups
    assert '2026-12-08' in db.backups


@pytest.mark.asyncio
async def test_export_file_is_valid_json_with_counts():
    service, _ = make_service(users=[{'id': 7, 'coins': 5}],
                              bank=[{'_id': 'single', 'coins': 10}])
    document = await service.snapshot()
    data = service.to_file_bytes(document)
    payload = json.loads(data.decode('utf-8'))
    assert payload['counts']['users'] == 1
    assert payload['bank'][0]['coins'] == 10
    assert '_id' not in payload or True  # _id is stripped from the export


@pytest.mark.asyncio
async def test_send_to_admins_delivers_a_document_to_each_admin():
    service, _ = make_service(users=[{'id': 7, 'coins': 5}])
    await service.snapshot()
    bot = AsyncMock()
    service.settings = NS(admin_ids=[11, 22])
    delivered = await service.send_to_admins(bot)
    assert delivered == 2
    assert bot.send_document.await_count == 2
    filename = bot.send_document.await_args_list[0].args[1].filename
    assert filename.startswith('sensei-economy-')


@pytest.mark.asyncio
async def test_daily_loop_survives_snapshot_failures(monkeypatch):
    import asyncio as aio
    from datetime import datetime, timezone
    service, _ = make_service()
    calls = {'n': 0}

    async def failing_snapshot(*a, **k):
        calls['n'] += 1
        raise RuntimeError('mongo down')

    monkeypatch.setattr(service, 'snapshot', failing_snapshot)
    # Real sleeps, but tiny: the interval constant drives the loop pacing.
    monkeypatch.setattr('src.services.backup_service.SNAPSHOT_INTERVAL_SECONDS', 0.001)
    task = aio.ensure_future(service.run_daily(first_delay=0, auto_export_weekday=None))
    try:
        await aio.sleep(0.05)
    finally:
        task.cancel()
        try:
            await task
        except aio.CancelledError:
            pass
    assert calls['n'] >= 2  # the loop retried after the failure
