"""Free-tier data hygiene: ledger archives, ticket TTL, storage report."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from src.services.data_hygiene import DataHygieneService, TICKET_TTL_SECONDS


class Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, key, direction):
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length=None):
        return self._docs[:length] if length else self._docs


class FakeCollection:
    def __init__(self, docs=None):
        self.docs = {d['_id']: dict(d) for d in docs or []}
        self.deleted = []
        self.upserts = []
        self.indexes = []
        self.updates = []

    def find(self, query, projection=None):
        cutoff = query['created_at']['$lt']
        out = [dict(d) for d in self.docs.values()
               if isinstance(d.get('created_at'), datetime) and d['created_at'] < cutoff]
        return Cursor(out)

    async def delete_many(self, query):
        ids = query['_id']['$in']
        removed = [i for i in ids if i in self.docs]
        for i in removed:
            del self.docs[i]
        self.deleted.extend(removed)
        return NS(deleted_count=len(removed))

    async def update_one(self, query, changes, upsert=False):
        self.upserts.append((dict(query), changes))
        return NS(modified_count=1)

    async def update_many(self, query, changes):
        self.updates.append((dict(query), changes))
        return NS(modified_count=1)

    async def create_index(self, keys, **kwargs):
        self.indexes.append((keys, kwargs))


def make_service(transactions=None, tickets=None):
    archives = FakeCollection()
    transactions = FakeCollection(transactions)
    tickets = FakeCollection(tickets)
    db = NS(transactions=transactions, transaction_archives=archives, tickets=tickets)
    return DataHygieneService(NS(database=db)), db


def tx(_id, days_ago, tx_type='message_reward', coins=1.0, xp=2):
    return {'_id': _id, 'tx_type': tx_type, 'coins_change': coins, 'xp_change': xp,
            'created_at': datetime.now(timezone.utc) - timedelta(days=days_ago)}


@pytest.mark.asyncio
async def test_archive_moves_only_old_rows_and_keeps_recent():
    no_date = {'_id': 'no_date', 'tx_type': 'legacy', 'coins_change': 0,
               'xp_change': 0}  # no created_at: never selected
    service, db = make_service(transactions=[
        tx('old1', 200), tx('old2', 190, tx_type='game_win', coins=5),
        tx('recent', 10), no_date,
    ])
    result = await service.archive_old_transactions()
    assert result['archived'] == 2
    assert set(db.transactions.docs) == {'recent', 'no_date'}  # recent + missing-date stay
    assert len(db.transaction_archives.upserts) == 2
    message_rows = [u for u in db.transaction_archives.upserts
                    if u[0]['_id'].endswith('|message_reward')]
    inc = message_rows[0][1]['$inc']
    assert inc['count'] == 1 and inc['coins_sum'] == 1.0


@pytest.mark.asyncio
async def test_archive_folds_same_day_and_type_into_one_summary():
    service, db = make_service(transactions=[
        tx('a', 200), tx('b', 200, coins=3.5),
    ])
    await service.archive_old_transactions()
    assert len(db.transaction_archives.upserts) == 1
    inc = db.transaction_archives.upserts[0][1]['$inc']
    assert inc['count'] == 2
    assert inc['coins_sum'] == 4.5
    assert inc['xp_sum'] == 4.0


@pytest.mark.asyncio
async def test_empty_ledger_archives_nothing():
    service, db = make_service()
    assert await service.archive_old_transactions() == {'archived': 0, 'summaries_touched': 0}
    assert db.transaction_archives.upserts == []


@pytest.mark.asyncio
async def test_ticket_ttl_backfills_legacy_burns_and_creates_index():
    service, db = make_service(tickets=[
        {'_id': 'legacy', 'burned': True},                       # needs backfill
        {'_id': 'modern', 'burned': True, 'burned_at': 'set'},   # left alone
        {'_id': 'live', 'burned': False},                        # untouched
    ])
    await service.ensure_ticket_ttl()
    query, changes = db.tickets.updates[0]
    assert changes['$set']['burned_at']
    assert '$and' in query and {'$or': [{'burned': True}, {'is_burned': True}]} in query['$and']
    keys, kwargs = db.tickets.indexes[0]
    assert keys == [('burned_at', 1)]
    assert kwargs['expireAfterSeconds'] == TICKET_TTL_SECONDS


@pytest.mark.asyncio
async def test_storage_report_flags_over_threshold():
    service, _ = make_service()

    def command(cmd, *args):
        if cmd == 'dbstats':
            return {'dataSize': 450e6, 'storageSize': 400e6, 'indexSize': 50e6,
                    'objects': 1000}
        size = 40e6 if args and args[0] == 'users' else 10e6
        return {'count': 10, 'size': size, 'storageSize': size * 0.9,
                'totalIndexSize': 5e6}

    service.db.command = AsyncMock(side_effect=command)
    service.db.list_collection_names = AsyncMock(return_value=['users', 'tickets'])
    report = await service.storage_report()
    assert report['data_mb'] == 450.0
    assert report['healthy'] is False  # 450MB > 400MB guard
    assert report['collections'][0]['name'] == 'users'  # largest first
    assert report['collections'][0]['size_mb'] == 40.0


@pytest.mark.asyncio
async def test_storage_report_survives_denied_stats():
    service, _ = make_service()

    def deny(cmd, *a):
        raise RuntimeError('not authorized')

    service.db.command = AsyncMock(side_effect=deny)
    report = await service.storage_report()
    assert report['healthy'] is None and report['error'] == 'RuntimeError'


def test_fold_archive_rows_keeps_adminstats_all_time():
    from src.services.stats_service import fold_archive_rows
    live = {'message_reward': {'count': 10, 'total_amount': 20.0},
            'ban_confiscation': {'count': 1, 'total_amount': -50.0}}
    archived = [{'_id': 'message_reward', 'count': 90, 'total_amount': 180.0},
                {'_id': 'ban_confiscation', 'count': 4, 'total_amount': -200.0},
                {'_id': None, 'count': 2, 'total_amount': 1.0}]
    merged = fold_archive_rows(live, archived)
    assert merged['message_reward'] == {'count': 100, 'total_amount': 200.0}
    assert merged['ban_confiscation']['total_amount'] == -250.0
    assert merged['unknown']['count'] == 2
    # the input is not mutated
    assert live['message_reward']['count'] == 10


@pytest.mark.asyncio
async def test_adminstats_read_folds_archives():
    """_read_admin_stats wiring: archives enter by_type even when live is empty."""
    from src.services.stats_service import StatsService
    service = StatsService.__new__(StatsService)
    service.db = NS(transaction_archives=NS(
        aggregate=lambda pipeline, session=None: Cursor(
            [{'_id': 'message_reward', 'count': 7, 'total_amount': 14.0}])))
    by_type = await service._fold_transaction_archives({}, session=None)
    assert by_type['message_reward'] == {'count': 7, 'total_amount': 14.0}
