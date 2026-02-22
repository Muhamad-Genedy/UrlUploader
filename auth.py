"""
Authentication & rate-limiting module.
"""

import time
import logging
from functools import wraps

from pyrogram import Client
from pyrogram.types import Message

from config import Config

logger = logging.getLogger(__name__)


def is_authorized(user_id: int) -> bool:
    """Check if a user ID is in the whitelist."""
    return user_id in Config.ALLOWED_USERS


class RateLimiter:
    """Per-user rate limiter using in-memory timestamps."""

    def __init__(self, cooldown: int | None = None):
        self._cooldown = cooldown or Config.RATE_LIMIT_SECONDS
        self._last_request: dict[int, float] = {}

    def check(self, user_id: int) -> tuple[bool, float]:
        """
        Returns (allowed, remaining_seconds).
        If allowed is False, remaining_seconds indicates wait time.
        """
        now = time.monotonic()
        last = self._last_request.get(user_id, 0.0)
        elapsed = now - last

        if elapsed < self._cooldown:
            return False, round(self._cooldown - elapsed, 1)

        self._last_request[user_id] = now
        return True, 0.0

    def reset(self, user_id: int) -> None:
        """Reset the cooldown for a user (e.g. after an error)."""
        self._last_request.pop(user_id, None)


# Global rate limiter instance
rate_limiter = RateLimiter()


def authorized(func):
    """
    Decorator for Pyrogram handlers.
    Enforces whitelist check + rate limiting.
    """

    @wraps(func)
    async def wrapper(client: Client, message: Message, *args, **kwargs):
        user_id = message.from_user.id if message.from_user else 0

        # Whitelist check
        if not is_authorized(user_id):
            logger.warning("Unauthorized access attempt by user %d", user_id)
            await message.reply_text("⛔ You are not authorized to use this bot.")
            return

        # Rate limit check
        allowed, remaining = rate_limiter.check(user_id)
        if not allowed:
            await message.reply_text(
                f"⏳ Rate limit — please wait **{remaining}s** before sending another request.",
            )
            return

        return await func(client, message, *args, **kwargs)

    return wrapper
