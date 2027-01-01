"""Nightly economy snapshots — the M0 safety net.

Free shared Mongo tiers provide no point-in-time recovery: if the cluster is
lost, the economy is lost with it. This service keeps a small rolling ring of
JSON snapshots inside the database itself (last 7 days) so a bad migration or
operator mistake is reversible. The newest snapshot can be handed to the
admins as a Telegram file **on demand only** (``/backupnow``) so a copy also
exists outside the cluster — the loop never DMs admins by itself.
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

KEEP_DAYS = 7
SNAPSHOT_INTERVAL_SECONDS = 24 * 3600
FIRST_DELAY_SECONDS = 90

# Only economy-relevant fields are copied: the snapshot must stay small
# enough for a Telegram document even on a large audience.
USER_FIELDS = (
    'id', 'username', 'first_name', 'is_banned', 'coins', 'xp',
    'messages_count', 'wins', 'losses', 'has_katana', 'katana_length',
    'referrer_id', 'referral_version', 'referral_bonus_paid',
    'referral_activity_days', 'daily_streak', 'last_daily', 'language',
)
BANK_FIELDS = ('coins', 'balance', 'total_emitted', 'burned', 'emission_cap',
               'confiscated')


class BackupService:
    """Rolling in-database snapshots plus admin file export."""

    def __init__(self, mongo_client, settings):
        self.db = mongo_client.database
        self.settings = settings
        self.backups = self.db.backups

    # ---------------------------------------------------------------- snapshot
    async def snapshot(self, *, created_at: datetime | None = None) -> Dict[str, Any]:
        """Capture the treasury and store it as today's snapshot document."""
        now = created_at or datetime.now(timezone.utc)
        day = now.strftime('%Y-%m-%d')
        user_projection = {field: 1 for field in USER_FIELDS}
        users: List[Dict[str, Any]] = []
        async for doc in self.db.users.find({}, user_projection):
            users.append(doc)
        bank = []
        async for doc in self.db.bank.find({}, {field: 1 for field in BANK_FIELDS}):
            bank.append(doc)
        escrows = []
        async for doc in self.db.duel_escrows.find({}):
            escrows.append(doc)
        tickets = []
        async for doc in self.db.tickets.find(
                {'$or': [{'burned': False}, {'burned': {'$exists': False}}]},
                {'code': 1, 'user_id': 1, 'created_at': 1}):
            tickets.append(doc)

        document = {
            '_id': day,
            'created_at': now,
            'counts': {
                'users': len(users), 'bank_docs': len(bank),
                'escrows': len(escrows), 'tickets': len(tickets),
            },
            'users': users,
            'bank': bank,
            'duel_escrows': escrows,
            'active_tickets': tickets,
        }
        # Same-day reruns replace the document: the snapshot is idempotent.
        await self.backups.replace_one({'_id': day}, document, upsert=True)
        cutoff = (now - timedelta(days=KEEP_DAYS - 1)).strftime('%Y-%m-%d')
        await self.backups.delete_many({'_id': {'$lt': cutoff}})
        logger.info('Economy snapshot stored day=%s users=%s escrows=%s tickets=%s',
                    day, len(users), len(escrows), len(tickets))
        return document

    async def latest(self) -> Dict[str, Any] | None:
        cursor = self.backups.find({}).sort('_id', -1).limit(1)
        async for doc in cursor:
            return doc
        return None

    # ------------------------------------------------------------------ export
    @staticmethod
    def to_file_bytes(document: Dict[str, Any]) -> bytes:
        payload = dict(document)
        payload.pop('_id', None)
        text = json.dumps(payload, default=str, ensure_ascii=False,
                          separators=(',', ':'))
        return text.encode('utf-8')

    async def send_to_admins(self, bot, document: Dict[str, Any] | None = None) -> int:
        """Deliver the newest snapshot as a JSON file to every admin.

        On-demand helper (``/backupnow`` и ручные вызовы); фоновый цикл
        её не использует — автоотправки в ЛС нет.
        """
        doc = document if document is not None else await self.latest()
        if not doc:
            logger.warning('No economy snapshot available for admin export')
            return 0
        data = self.to_file_bytes(doc)
        delivered = 0
        for admin_id in self.settings.admin_ids:
            try:
                from aiogram.types import BufferedInputFile
                await bot.send_document(
                    admin_id,
                    BufferedInputFile(data, filename=f"sensei-economy-{doc['_id']}.json"),
                    caption=f"💾 Снапшот казны {doc['_id']} · "
                            f"юзеров: {doc['counts']['users']}",
                )
                delivered += 1
            except Exception:
                logger.exception('Snapshot export failed for admin=%s', admin_id)
        return delivered

    # -------------------------------------------------------------------- loop
    @staticmethod
    def _fresh_wait_seconds(created_at, *, now: datetime | None = None) -> float:
        """Seconds until the next snapshot is due; 0.0 when one is due now.

        Fail-open: any unusable timestamp means "snapshot now" (the old
        behaviour), never an exception raised into the loop.
        """
        if created_at is None:
            return 0.0
        try:
            moment = created_at
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            age = ((now or datetime.now(timezone.utc)) - moment).total_seconds()
        except Exception:
            return 0.0
        return min(SNAPSHOT_INTERVAL_SECONDS,
                   max(0.0, SNAPSHOT_INTERVAL_SECONDS - age))

    async def run_daily(self, *, first_delay: float = FIRST_DELAY_SECONDS) -> None:
        """Snapshot now-ish, then once a day — без единого сообщения в ЛС.

        Доставка файла админам — только по запросу (``/backupnow``):
        автоспам «💾 Снапшот казны …» в личку убран по требованию.

        После рестартов/деплоев (а на бесплатном инстансе они бывают по
        несколько раз в сутки) свежий дневной снапшот уже лежит в базе —
        не пересобираем его тут же, а ждём его 24-часового срока.
        """
        await asyncio.sleep(first_delay)
        try:
            latest_doc = await self.latest()
            wait = self._fresh_wait_seconds(
                latest_doc.get('created_at') if latest_doc else None)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Snapshot freshness check failed; snapshotting now')
            wait = 0.0
        if wait > 0:
            logger.info('Economy snapshot is fresh; next one in %.0f seconds', wait)
            await asyncio.sleep(wait)
        while True:
            try:
                await self.snapshot()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A failed snapshot must never kill the loop; the next night retries.
                logger.exception('Nightly economy snapshot failed')
            await asyncio.sleep(SNAPSHOT_INTERVAL_SECONDS)
