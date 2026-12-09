"""
MongoDB client wrapper using Motor.
"""
from collections import deque
from time import perf_counter
from typing import Deque, Optional
from urllib.parse import parse_qs, urlsplit
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from src.core.config import settings


class MongoClient:
    """Wrapper for Motor async MongoDB client."""

    def __init__(self):
        self._client: Optional[AsyncIOMotorClient] = None
        self._db: Optional[AsyncIOMotorDatabase] = None
        self._ping_latencies: Deque[float] = deque(maxlen=100)

    async def measure_ping(self) -> float:
        """One ping round-trip in seconds; kept in a small rolling window."""
        started = perf_counter()
        await self._db.command("ping")
        latency = perf_counter() - started
        self._ping_latencies.append(latency)
        return latency

    def ping_stats(self) -> dict:
        """p50/p95/max over the recent pings (for /health/mongo)."""
        values = sorted(self._ping_latencies)
        if not values:
            return {'samples': 0}
        def pct(p):
            idx = max(0, min(len(values) - 1, round(p / 100 * (len(values) - 1))))
            return round(values[idx] * 1000, 2)
        return {'samples': len(values), 'p50_ms': pct(50), 'p95_ms': pct(95),
                'max_ms': round(values[-1] * 1000, 2)}

    async def connect(self):
        """Connect to MongoDB."""
        if self._client is None:
            parsed = urlsplit(settings.mongo_uri)
            query_keys = {key.lower() for key in parse_qs(parsed.query)}
            kwargs = {}
            if 'maxpoolsize' not in query_keys:
                # Free shared Mongo tiers cap and bill per open connection.
                # A modest explicit pool keeps memory and the connection cap
                # safe for a single-process bot; the URI option wins if set.
                kwargs['maxPoolSize'] = settings.mongo_max_pool_size
            self._client = AsyncIOMotorClient(settings.mongo_uri, **kwargs)
            if settings.mongo_db:
                self._db = self._client[settings.mongo_db]
            else:
                # Fallback to database name from URI if available, otherwise raise error
                # Parse database name from URI if present (mongodb://host:port/dbname)
                db_name = parsed.path.lstrip('/')
                if db_name:
                    self._db = self._client[db_name]
                else:
                    self._db = self._client.get_default_database()
            # Optionally ping to verify connection
            await self._db.command("ping")

    async def close(self):
        """Close MongoDB connection."""
        if self._client:
            self._client.close()
            self._client = None
            self._db = None

    @property
    def database(self) -> AsyncIOMotorDatabase:
        """Get the default database."""
        if self._db is None:
            raise RuntimeError("MongoDB not connected. Call connect() first.")
        return self._db

    def get_collection(self, name: str):
        """Get a collection by name."""
        return self.database[name]