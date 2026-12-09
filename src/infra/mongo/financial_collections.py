"""Prepare empty collection namespaces before financially sensitive work.

Only missing collections are created. No documents, indexes, balances, or
transactions are edited. A failure is reported; callers must not infer that
financial operations are safe solely because this preparation was attempted.
"""
import asyncio
import logging

from pymongo.errors import OperationFailure

logger = logging.getLogger(__name__)

# Collections implicated in the reproduced first-use duel/exchange race.
COLLECTIONS = ('duel_escrows', 'transactions', 'tickets')

# Indexes the hot paths silently depend on. ``users.id`` unique is the
# duplicate-profile guard: get_or_create treats DuplicateKeyError as "the
# other write won", which is only true if the index exists. ``tickets.code``
# serves the burn/burn-check lookups by code.
FINANCIAL_INDEXES = (
    ('users', [('id', 1)], {'unique': True}),
    ('tickets', [('code', 1)], {}),
)

# /senseitop sorts the whole users collection on every call; without these
# indexes each command is a full collection scan at any real audience size.
LEADERBOARD_INDEXES = (
    ('users', [('xp', -1)], {}),
    ('users', [('coins', -1)], {}),
    ('users', [('messages_count', -1)], {}),
    ('tickets', [('user_id', 1)], {}),
)


async def prepare_financial_collections(db):
    """Create namespaces outside transactions before polling or recovery.

    create is safe to repeat and does not modify an existing collection. A
    namespace conflict during *this create command* is safe to retry; this is
    deliberately not a retry of a money transaction or its commit.
    """
    failed = []
    for name in COLLECTIONS:
        for attempt in range(4):
            try:
                await db.command('create', name)
            except OperationFailure as exc:
                if exc.code == 48:  # NamespaceExists, including a concurrent creator
                    break
                if exc.code == 112 and attempt < 3:
                    await asyncio.sleep(0.05 * (2 ** attempt))
                    continue
                logger.warning('Financial collection preparation failed collection=%s error_type=%s code=%s',
                               name, type(exc).__name__, exc.code)
                failed.append(name)
                break
            except Exception as exc:
                logger.warning('Financial collection preparation failed collection=%s error_type=%s',
                               name, type(exc).__name__)
                failed.append(name)
                break
            else:
                break
    return failed


async def ensure_financial_indexes(db):
    """Create the hot-path financial indexes once, idempotently.

    A duplicate-key failure means the production data already violates the
    constraint: report it and continue — startup must not crash, and the
    dedup-by-error semantics degrade to the pre-index behaviour until the
    data is cleaned.
    """
    return await _create_indexes(db, FINANCIAL_INDEXES, 'financial')


async def ensure_leaderboard_indexes(db):
    """Create the leaderboard sort indexes once, idempotently."""
    return await _create_indexes(db, LEADERBOARD_INDEXES, 'leaderboard')


async def _create_indexes(db, specs, what):
    failed = []
    for name, keys, options in specs:
        try:
            await db[name].create_index(keys, **options)
        except OperationFailure as exc:
            # IndexNotFound-family or duplicate data (code 11000): visible, not fatal.
            logger.warning('%s index creation failed collection=%s index=%s code=%s',
                           what, name, keys, exc.code)
            failed.append(f'{name}:{keys}')
        except Exception as exc:
            logger.warning('%s index creation failed collection=%s index=%s error_type=%s',
                           what, name, keys, type(exc).__name__)
            failed.append(f'{name}:{keys}')
    return failed
