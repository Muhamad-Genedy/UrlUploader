"""
Upload engine — sends files to Telegram with real-time progress updates.
"""

import os
import time
import logging
from typing import Callable, Awaitable

from pyrogram import Client
from pyrogram.types import Message
from pyrogram.errors import FloodWait

from config import Config
from utils import format_size

logger = logging.getLogger(__name__)

# Type alias for progress callbacks
UploadProgressCallback = Callable[[float, float, float, int, str], Awaitable[None]]

# Extensions for smart media type detection
_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".m4v", ".3gp"}
_AUDIO_EXTS = {".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a", ".wma", ".opus"}


async def upload_file(
    client: Client,
    chat_id: int,
    file_path: str,
    progress_cb: UploadProgressCallback | None = None,
    caption: str | None = None,
) -> Message | None:
    """
    Upload a file to Telegram with progress tracking.
    Auto-detects media type (video/audio/document).
    Retries on FloodWait and transient errors.
    Optionally forwards to UPLOAD_CHANNEL.
    """
    filename = os.path.basename(file_path)
    file_size = os.path.getsize(file_path)
    ext = os.path.splitext(filename)[1].lower()

    if file_size > Config.MAX_FILE_SIZE:
        raise ValueError(
            f"File too large to upload: {format_size(file_size)} "
            f"(Telegram limit: {format_size(Config.MAX_FILE_SIZE)})"
        )

    if not caption:
        caption = f"📁 `{filename}`\n📦 {format_size(file_size)}"

    # Build the Pyrogram progress wrapper
    start_time = time.monotonic()
    last_update = 0.0

    async def _progress(current: int, total: int) -> None:
        nonlocal last_update
        now = time.monotonic()
        if now - last_update < Config.PROGRESS_INTERVAL:
            return
        last_update = now

        elapsed = now - start_time
        speed = current / elapsed if elapsed > 0 else 0
        eta = (total - current) / speed if speed > 0 else 0
        pct = current / total * 100 if total > 0 else 0

        if progress_cb:
            await progress_cb(pct, speed, eta, total, "📤 Uploading")

    # Retry wrapper
    msg = None
    for attempt in range(1, Config.MAX_RETRIES + 1):
        try:
            if ext in _VIDEO_EXTS:
                msg = await client.send_video(
                    chat_id=chat_id,
                    video=file_path,
                    caption=caption,
                    supports_streaming=True,
                    progress=_progress,
                )
            elif ext in _AUDIO_EXTS:
                msg = await client.send_audio(
                    chat_id=chat_id,
                    audio=file_path,
                    caption=caption,
                    progress=_progress,
                )
            else:
                msg = await client.send_document(
                    chat_id=chat_id,
                    document=file_path,
                    caption=caption,
                    force_document=True,
                    progress=_progress,
                )

            logger.info(
                "Upload complete: %s (%s) to chat %d",
                filename, format_size(file_size), chat_id,
            )
            break

        except FloodWait as e:
            logger.warning("FloodWait: sleeping %d seconds (attempt %d)", e.value, attempt)
            await __import__("asyncio").sleep(e.value)
        except Exception as exc:
            logger.error("Upload attempt %d failed: %s", attempt, exc)
            if attempt >= Config.MAX_RETRIES:
                raise
            await __import__("asyncio").sleep(2)

    # Forward to channel if configured
    if msg and Config.UPLOAD_CHANNEL:
        try:
            await msg.copy(Config.UPLOAD_CHANNEL)
            logger.info("Forwarded upload to channel %d", Config.UPLOAD_CHANNEL)
        except Exception as exc:
            logger.warning("Failed to forward to channel: %s", exc)

    return msg
