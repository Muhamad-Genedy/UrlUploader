"""
In-memory statistics tracker — no external storage required.
"""

import asyncio
import time
import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class UserStats:
    """Per-user download statistics."""
    downloads: int = 0
    uploaded_bytes: int = 0
    last_active: float = 0.0


class StatsTracker:
    """Thread-safe, in-memory stats tracker (singleton)."""

    _instance: "StatsTracker | None" = None

    def __new__(cls) -> "StatsTracker":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._lock = asyncio.Lock()
        self.total_downloads: int = 0
        self.total_uploaded_bytes: int = 0
        self._per_user: dict[int, UserStats] = {}
        logger.info("StatsTracker initialized")

    async def record_download(self, user_id: int, size_bytes: int) -> None:
        """Record a completed download+upload cycle."""
        async with self._lock:
            self.total_downloads += 1
            self.total_uploaded_bytes += size_bytes

            if user_id not in self._per_user:
                self._per_user[user_id] = UserStats()

            user = self._per_user[user_id]
            user.downloads += 1
            user.uploaded_bytes += size_bytes
            user.last_active = time.time()

        logger.info(
            "Stats recorded — user=%d, size=%d, total_downloads=%d",
            user_id, size_bytes, self.total_downloads,
        )

    async def get_stats(self) -> dict:
        """Return a snapshot of global stats."""
        async with self._lock:
            return {
                "total_downloads": self.total_downloads,
                "total_uploaded_bytes": self.total_uploaded_bytes,
                "users": {
                    uid: {
                        "downloads": u.downloads,
                        "uploaded_bytes": u.uploaded_bytes,
                        "last_active": u.last_active,
                    }
                    for uid, u in self._per_user.items()
                },
            }

    async def get_user_stats(self, user_id: int) -> UserStats | None:
        """Return stats for a specific user."""
        async with self._lock:
            return self._per_user.get(user_id)
