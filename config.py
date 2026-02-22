"""
Configuration module — loads all settings from environment variables.
"""

import os
import sys
import logging

logger = logging.getLogger(__name__)


class Config:
    """Central configuration loaded from environment variables."""

    # ── Pyrogram credentials ──────────────────────────────────────────
    API_ID: int = int(os.getenv("API_ID", "0"))
    API_HASH: str = os.getenv("API_HASH", "")
    BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")

    # ── Access control ────────────────────────────────────────────────
    ALLOWED_USERS: list[int] = [
        int(uid.strip())
        for uid in os.getenv("ALLOWED_USERS", "").split(",")
        if uid.strip().isdigit()
    ]

    # ── Upload destination ────────────────────────────────────────────
    # Optional: channel ID to forward uploads to (e.g. -1001234567890)
    UPLOAD_CHANNEL: int | None = (
        int(os.getenv("UPLOAD_CHANNEL"))
        if os.getenv("UPLOAD_CHANNEL")
        else None
    )

    # ── Limits ────────────────────────────────────────────────────────
    MAX_FILE_SIZE: int = 2 * 1024 * 1024 * 1024          # 2 GB
    MAX_CONCURRENT: int = int(os.getenv("MAX_CONCURRENT", "2"))
    CHUNK_SIZE: int = 1 * 1024 * 1024                     # 1 MB
    MAX_RETRIES: int = 2

    # ── Rate limiting ─────────────────────────────────────────────────
    RATE_LIMIT_SECONDS: int = int(os.getenv("RATE_LIMIT_SECONDS", "5"))

    # ── Progress updates ──────────────────────────────────────────────
    PROGRESS_INTERVAL: float = 2.0                         # seconds

    # ── Paths ─────────────────────────────────────────────────────────
    DOWNLOAD_DIR: str = os.getenv("DOWNLOAD_DIR", "/tmp/downloads")

    @classmethod
    def validate(cls) -> None:
        """Validate required configuration at startup."""
        errors: list[str] = []

        if not cls.API_ID:
            errors.append("API_ID is not set")
        if not cls.API_HASH:
            errors.append("API_HASH is not set")
        if not cls.BOT_TOKEN:
            errors.append("BOT_TOKEN is not set")
        if not cls.ALLOWED_USERS:
            errors.append("ALLOWED_USERS is not set (comma-separated user IDs)")

        if errors:
            for err in errors:
                logger.critical("Config error: %s", err)
            sys.exit(1)

        # Ensure download directory exists
        os.makedirs(cls.DOWNLOAD_DIR, exist_ok=True)

        logger.info(
            "Config loaded — %d allowed user(s), concurrency=%d, channel=%s",
            len(cls.ALLOWED_USERS),
            cls.MAX_CONCURRENT,
            cls.UPLOAD_CHANNEL or "disabled",
        )
