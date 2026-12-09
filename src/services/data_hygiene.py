"""Free-tier data hygiene: bound ledger growth, expire dead tickets, report size.

Mongo M0 caps storage (~512MB). The transactions ledger grows on every
message/game and would eventually fill the tier, so old rows are folded into
per-day-per-type summaries (``transaction_archives``) and deleted in bounded
batches. ``adminstats`` keeps its all-time semantics by folding the summaries
back in (see :func:`stats_service.fold_archive_rows`). Burned tickets — dead
assets — get a TTL index once a ``burned_at`` backfill marks them.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

ARCHIVE_AFTER_DAYS = 180
ARCHIVE_BATCH = 2000
TICKET_TTL_SECONDS = 60 * 86400
STORAGE_WARN_MB = 400.0


class DataHygieneService:
    """Bounded, restart-safe maintenance over the growth-heavy collections."""

    def __init__(self, mongo_client):
        self.db = mongo_client.database
        self.transactions = self.db.transactions
        self.archives = self.db.transaction_archives
        self.tickets = self.db.tickets

    # ----------------------------------------------------------- transactions
    async def archive_old_transactions(self, *, days: int = ARCHIVE_AFTER_DAYS,
                                       batch: int = ARCHIVE_BATCH) -> dict:
        """Fold one bounded batch of old transactions into daily summaries."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        rows = await self.transactions.find(
            {'created_at': {'$lt': cutoff, '$ne': None}}).sort(
            'created_at', 1).limit(batch).to_list(batch)
        if not rows:
            return {'archived': 0, 'summaries_touched': 0}
        folded: dict = {}
        ids = []
        for row in rows:
            created = row.get('created_at')
            if not isinstance(created, datetime):
                continue
            day = created.astimezone(timezone.utc).strftime('%Y-%m-%d')
            tx_type = row.get('tx_type') or 'unknown'
            key = (day, tx_type)
            entry = folded.setdefault(key, {'count': 0, 'coins': 0.0, 'xp': 0.0})
            entry['count'] += 1
            entry['coins'] += float(row.get('coins_change') or 0.0)
            entry['xp'] += float(row.get('xp_change') or 0.0)
            ids.append(row['_id'])
        if not ids:
            return {'archived': 0, 'summaries_touched': 0}
        for (day, tx_type), entry in folded.items():
            await self.archives.update_one(
                {'_id': f'{day}|{tx_type}'},
                {'$inc': {'count': entry['count'], 'coins_sum': entry['coins'],
                          'xp_sum': entry['xp']},
                 '$set': {'day': day, 'tx_type': tx_type,
                          'updated_at': datetime.now(timezone.utc)}},
                upsert=True)
        result = await self.transactions.delete_many({'_id': {'$in': ids}})
        logger.info('Archived %s transactions (%s summaries) older than %s days',
                    result.deleted_count, len(folded), days)
        return {'archived': result.deleted_count,
                'summaries_touched': len(folded)}

    # ---------------------------------------------------------------- tickets
    async def ensure_ticket_ttl(self) -> None:
        """Burned tickets are dead assets: mark legacy ones, then TTL-expire."""
        await self.tickets.update_many(
            {'$and': [
                {'burned_at': {'$exists': False}},
                {'$or': [{'burned': True}, {'is_burned': True}]},
            ]},
            {'$set': {'burned_at': datetime.now(timezone.utc)}})
        await self.tickets.create_index([('burned_at', 1)],
                                        expireAfterSeconds=TICKET_TTL_SECONDS)
        logger.info('Ticket TTL ensured (burned tickets expire after %s days)',
                    TICKET_TTL_SECONDS // 86400)

    # ---------------------------------------------------------------- storage
    async def storage_report(self) -> dict:
        """One snapshot of DB size for /health/storage and log alerts."""
        try:
            dbstats = await self.db.command('dbstats')
        except Exception as exc:
            logger.warning('dbstats unavailable: %s', type(exc).__name__)
            return {'healthy': None, 'error': type(exc).__name__}
        total_mb = round(float(dbstats.get('dataSize', 0)) / 1e6, 1)
        storage_mb = round(float(dbstats.get('storageSize', 0)) / 1e6, 1)
        index_mb = round(float(dbstats.get('indexSize', 0)) / 1e6, 1)
        collections = []
        try:
            names = await self.db.list_collection_names()
        except Exception:
            names = []
        for name in sorted(names):
            try:
                stats = await self.db.command('collstats', name)
                collections.append({
                    'name': name,
                    'objects': stats.get('count', 0),
                    'size_mb': round(float(stats.get('size', 0)) / 1e6, 2),
                    'storage_mb': round(float(stats.get('storageSize', 0)) / 1e6, 2),
                    'index_mb': round(float(stats.get('totalIndexSize', 0)) / 1e6, 2),
                })
            except Exception:
                collections.append({'name': name, 'error': 'stats unavailable'})
        collections.sort(key=lambda c: c.get('size_mb', 0), reverse=True)
        healthy = total_mb < STORAGE_WARN_MB
        if not healthy:
            logger.warning('Mongo storage above free-tier guard: %.1fMB (limit %.0fMB)',
                           total_mb, STORAGE_WARN_MB)
        return {'data_mb': total_mb, 'storage_mb': storage_mb,
                'index_mb': index_mb, 'objects': dbstats.get('objects', 0),
                'collections': collections[:15],
                'warn_threshold_mb': STORAGE_WARN_MB, 'healthy': healthy}

    # ------------------------------------------------------------------- loop
    async def run_daily(self, *, first_delay: float = 120.0) -> None:
        """After boot: ticket TTL once, then nightly archive + size report."""
        await asyncio.sleep(first_delay)
        try:
            await self.ensure_ticket_ttl()
        except Exception:
            logger.exception('Ticket TTL setup failed (retried next night)')
        while True:
            try:
                await self.archive_old_transactions()
                report = await self.storage_report()
                if report.get('data_mb') is not None:
                    logger.info('Storage report: %.1fMB data / %.1fMB index',
                                report['data_mb'], report['index_mb'])
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception('Data hygiene pass failed (retried next night)')
            await asyncio.sleep(24 * 3600)
