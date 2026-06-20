"""轻量级 TTL 内存缓存 — 避免同一城市/路线的重复 MCP 调用"""
import time
import asyncio
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


class TTLCache:
    """基于 dict + 时间戳的 TTL 缓存, 零依赖"""

    def __init__(self, default_ttl: int = 3600):
        self._store: dict[str, tuple[Any, float]] = {}
        self._default_ttl = default_ttl
        self._lock = asyncio.Lock()
        self._hits = 0
        self._misses = 0

    async def get(self, key: str, ttl: int = None) -> Optional[Any]:
        ttl = ttl or self._default_ttl
        async with self._lock:
            if key in self._store:
                value, ts = self._store[key]
                if time.time() - ts < ttl:
                    self._hits += 1
                    logger.info("缓存命中: %s (命中率 %.0f%%)", key,
                                self._hits / max(self._hits + self._misses, 1) * 100)
                    return value
                del self._store[key]
            self._misses += 1
        return None

    async def set(self, key: str, value: Any):
        async with self._lock:
            self._store[key] = (value, time.time())

    async def invalidate(self, key: str):
        async with self._lock:
            self._store.pop(key, None)

    @property
    def stats(self) -> dict:
        return {
            "size": len(self._store),
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 3),
        }


# 三个专用缓存实例 (不同 TTL)
_attraction_cache = TTLCache(default_ttl=86400)    # 景点搜索: 24h
_weather_cache = TTLCache(default_ttl=7200)         # 天气查询: 2h
_route_cache = TTLCache(default_ttl=86400)          # 路线规划: 24h


def get_attraction_cache() -> TTLCache:
    return _attraction_cache


def get_weather_cache() -> TTLCache:
    return _weather_cache


def get_route_cache() -> TTLCache:
    return _route_cache


async def get_cache_stats() -> dict:
    """返回所有缓存的汇总统计"""
    return {
        "attraction": _attraction_cache.stats,
        "weather": _weather_cache.stats,
        "route": _route_cache.stats,
    }
