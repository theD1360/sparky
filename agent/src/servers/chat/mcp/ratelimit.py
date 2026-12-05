"""Fixed-window rate limiter (Redis counter, in-process fallback)."""

from __future__ import annotations

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

_REDIS_RETRY_SECONDS = 30.0


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int, prefix: str, use_redis: bool = True):
        self.limit = limit
        self.window = window_seconds
        self.prefix = prefix
        self.use_redis = use_redis
        self._memory: dict[str, tuple[int, float]] = {}
        self._client = None
        self._redis_down_until = 0.0

    def _redis(self):
        if not self.use_redis or time.monotonic() < self._redis_down_until:
            return None
        if self._client is None:
            try:
                import redis.asyncio as aioredis

                from commands.bus_config import get_redis_url

                self._client = aioredis.from_url(
                    get_redis_url(),
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
            except Exception:
                self._redis_down_until = time.monotonic() + _REDIS_RETRY_SECONDS
                return None
        return self._client

    async def hit(self, key: str) -> bool:
        """Count one request; True when it is within the limit."""
        client = self._redis()
        if client is not None:
            bucket = int(time.time() // self.window)
            redis_key = f"{self.prefix}:{key}:{bucket}"
            try:
                count = await client.incr(redis_key)
                if count == 1:
                    await client.expire(redis_key, self.window + 5)
                return count <= self.limit
            except Exception as exc:
                logger.warning("rate limiter: redis unavailable (%s); using memory", exc)
                self._redis_down_until = time.monotonic() + _REDIS_RETRY_SECONDS
                self._client = None
        return self._hit_memory(key)

    def _hit_memory(self, key: str) -> bool:
        now = time.monotonic()
        count, start = self._memory.get(key, (0, now))
        if now - start >= self.window:
            count, start = 0, now
        count += 1
        self._memory[key] = (count, start)
        if len(self._memory) > 10000:  # bound memory
            for k in [k for k, (_, s) in self._memory.items() if now - s >= self.window]:
                self._memory.pop(k, None)
        return count <= self.limit

    def retry_after(self) -> int:
        return int(self.window - (time.time() % self.window)) + 1


def client_ip(scope: dict) -> Optional[str]:
    client = scope.get("client")
    return client[0] if client else None
