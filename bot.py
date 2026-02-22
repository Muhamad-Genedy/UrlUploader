"""
Telegram URL Uploader Bot — main entry point.

Handles /start, /stats, URL messages, and YouTube format selection callbacks.
Orchestrates the download→upload pipeline with real-time progress.
"""

import os
import shutil
import asyncio
import logging
import uuid

from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from pyrogram.errors import MessageNotModified

from config import Config
from auth import authorized, is_authorized, rate_limiter
from stats import StatsTracker
from queue_manager import TaskManager
from downloader import SmartDownloader, YtDlpDownloader, DownloadResult
from uploader import upload_file
from utils import (
    classify_url,
    URLType,
    extract_url,
    format_progress,
    format_size,
)

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-7s │ %(name)-18s │ %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("bot")

# Silence noisy libraries
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logging.getLogger("aiohttp").setLevel(logging.WARNING)

# ── Initialize ────────────────────────────────────────────────────────────────

Config.validate()

app = Client(
    name="url_uploader_bot",
    api_id=Config.API_ID,
    api_hash=Config.API_HASH,
    bot_token=Config.BOT_TOKEN,
    workdir=Config.DOWNLOAD_DIR,
)

task_manager = TaskManager()
smart_downloader = SmartDownloader()
ytdlp_downloader = YtDlpDownloader()
stats = StatsTracker()

# Store pending YouTube format selections: callback_id → {url, chat_id, user_id, msg_id}
_pending_formats: dict[str, dict] = {}


# ── Handlers ──────────────────────────────────────────────────────────────────

@app.on_message(filters.command("start") & filters.private)
@authorized
async def cmd_start(client: Client, message: Message) -> None:
    """Welcome message with usage instructions."""
    await message.reply_text(
        "👋 **URL Uploader Bot**\n\n"
        "Send me any URL and I'll download & upload it to Telegram.\n\n"
        "**Supported links:**\n"
        "• Direct HTTP/HTTPS file links\n"
        "• YouTube (with format selection)\n"
        "• Google Drive\n"
        "• Mega, Mediafire, Dropbox\n"
        "• Any yt-dlp supported platform\n\n"
        "**Commands:**\n"
        "• `/start` — This message\n"
        "• `/stats` — Download statistics\n\n"
        f"📦 Max file size: **{format_size(Config.MAX_FILE_SIZE)}**\n"
        f"⚡ Max concurrent: **{Config.MAX_CONCURRENT}**",
    )


@app.on_message(filters.command("stats") & filters.private)
@authorized
async def cmd_stats(client: Client, message: Message) -> None:
    """Show download statistics."""
    data = await stats.get_stats()
    user_stats = data["users"]

    text = (
        "📊 **Bot Statistics**\n\n"
        f"📥 Total downloads: **{data['total_downloads']}**\n"
        f"📦 Total uploaded: **{format_size(data['total_uploaded_bytes'])}**\n"
        f"⚡ Active tasks: **{task_manager.active_count}**\n"
    )

    if user_stats:
        text += "\n**Per-user:**\n"
        for uid, us in user_stats.items():
            text += (
                f"• `{uid}`: {us['downloads']} downloads, "
                f"{format_size(us['uploaded_bytes'])}\n"
            )

    await message.reply_text(text)


@app.on_message(filters.text & filters.private & ~filters.command(["start", "stats"]))
@authorized
async def handle_url(client: Client, message: Message) -> None:
    """Handle incoming URL messages."""
    url = extract_url(message.text)
    if not url:
        await message.reply_text("❌ No valid URL found in your message.")
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    url_type = classify_url(url)

    logger.info("URL received from user %d: %s (type: %s)", user_id, url, url_type.value)

    # YouTube → show format selection keyboard
    if url_type == URLType.YOUTUBE:
        await _handle_youtube(client, message, url)
        return

    # All other URLs → start download immediately
    status_msg = await message.reply_text("⏳ Preparing download...")

    # Notify if queue is full
    if task_manager.is_full:
        await status_msg.edit_text("⏳ Task queued — waiting for a free slot...")

    await task_manager.submit(
        _download_upload_pipeline(client, chat_id, user_id, url, url_type, status_msg),
        task_id=f"dl-{user_id}-{uuid.uuid4().hex[:6]}",
    )


async def _handle_youtube(client: Client, message: Message, url: str) -> None:
    """Fetch YouTube formats and present an inline keyboard."""
    status_msg = await message.reply_text("🔍 Fetching available formats...")

    try:
        formats = await ytdlp_downloader.get_formats(url)
    except Exception as exc:
        await status_msg.edit_text(f"❌ Failed to fetch formats:\n`{exc}`")
        rate_limiter.reset(message.from_user.id)
        return

    if not formats:
        # No selectable formats — download best directly
        await status_msg.edit_text("📥 No format selection available. Downloading best quality...")
        if task_manager.is_full:
            await status_msg.edit_text("⏳ Task queued — waiting for a free slot...")
        await task_manager.submit(
            _download_upload_pipeline(
                client, message.chat.id, message.from_user.id,
                url, URLType.YOUTUBE, status_msg,
            ),
        )
        return

    # Generate a unique callback ID
    cb_id = uuid.uuid4().hex[:8]
    _pending_formats[cb_id] = {
        "url": url,
        "chat_id": message.chat.id,
        "user_id": message.from_user.id,
    }

    # Build keyboard rows
    buttons = []
    row = []
    for fmt in formats[:8]:  # Limit to 8 formats
        label = f"🎬 {fmt['resolution']}"
        if fmt["filesize"]:
            label += f" ({format_size(fmt['filesize'])})"
        row.append(InlineKeyboardButton(label, callback_data=f"fmt:{cb_id}:{fmt['id']}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    # Add special buttons
    buttons.append([
        InlineKeyboardButton("🎵 Audio Only", callback_data=f"fmt:{cb_id}:audio_only"),
        InlineKeyboardButton("🏆 Best Quality", callback_data=f"fmt:{cb_id}:best"),
    ])
    buttons.append([
        InlineKeyboardButton("❌ Cancel", callback_data=f"fmt:{cb_id}:cancel"),
    ])

    title = formats[0].get("title", "Video") if formats else "Video"
    await status_msg.edit_text(
        f"🎬 **{title}**\n\nSelect quality:",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


@app.on_callback_query(filters.regex(r"^fmt:"))
async def handle_format_selection(client: Client, query: CallbackQuery) -> None:
    """Handle YouTube format selection from inline keyboard."""
    user_id = query.from_user.id

    if not is_authorized(user_id):
        await query.answer("⛔ Unauthorized", show_alert=True)
        return

    parts = query.data.split(":")
    if len(parts) != 3:
        await query.answer("❌ Invalid selection", show_alert=True)
        return

    _, cb_id, choice = parts
    pending = _pending_formats.pop(cb_id, None)

    if not pending:
        await query.answer("⏰ This selection has expired", show_alert=True)
        return

    if pending["user_id"] != user_id:
        await query.answer("⛔ This isn't your selection", show_alert=True)
        _pending_formats[cb_id] = pending  # Restore
        return

    if choice == "cancel":
        await query.message.edit_text("❌ Cancelled.")
        await query.answer()
        return

    url = pending["url"]
    chat_id = pending["chat_id"]

    audio_only = choice == "audio_only"
    format_id = None if choice in ("best", "audio_only") else choice

    await query.message.edit_text("⏳ Starting download...")
    await query.answer()

    if task_manager.is_full:
        await query.message.edit_text("⏳ Task queued — waiting for a free slot...")

    await task_manager.submit(
        _download_upload_pipeline(
            client, chat_id, user_id, url, URLType.YOUTUBE,
            query.message, format_id=format_id, audio_only=audio_only,
        ),
        task_id=f"yt-{user_id}-{uuid.uuid4().hex[:6]}",
    )


# ── Download → Upload Pipeline ───────────────────────────────────────────────

async def _download_upload_pipeline(
    client: Client,
    chat_id: int,
    user_id: int,
    url: str,
    url_type: URLType,
    status_msg: Message,
    format_id: str | None = None,
    audio_only: bool = False,
) -> None:
    """
    Full pipeline: download → upload → cleanup → stats.
    Auto-retries on failure up to MAX_RETRIES times.
    """
    # Create a unique temp directory for this download
    task_dir = os.path.join(Config.DOWNLOAD_DIR, uuid.uuid4().hex)
    os.makedirs(task_dir, exist_ok=True)
    last_text = ""

    async def _update_progress(pct: float, speed: float, eta: float, total: int, stage: str):
        """Update the status message with progress (throttled, dedup)."""
        nonlocal last_text
        text = format_progress(pct, speed, eta, total, stage)
        if text == last_text:
            return
        last_text = text
        try:
            await status_msg.edit_text(text)
        except MessageNotModified:
            pass
        except Exception as exc:
            logger.debug("Progress update failed: %s", exc)

    result: DownloadResult | None = None

    for attempt in range(1, Config.MAX_RETRIES + 1):
        try:
            # ── Download Phase ────────────────────────────────────────
            await status_msg.edit_text("📥 **Starting download...**")

            result = await smart_downloader.download(
                url=url,
                dest_dir=task_dir,
                url_type=url_type,
                format_id=format_id,
                audio_only=audio_only,
                progress_cb=_update_progress,
            )

            # ── Upload Phase ──────────────────────────────────────────
            last_text = ""  # Reset for upload progress
            await status_msg.edit_text("📤 **Starting upload...**")

            await upload_file(
                client=client,
                chat_id=chat_id,
                file_path=result.file_path,
                progress_cb=_update_progress,
            )

            # ── Success ───────────────────────────────────────────────
            await status_msg.edit_text(
                f"✅ **Upload complete!**\n\n"
                f"📁 `{result.filename}`\n"
                f"📦 Size: {format_size(result.size)}\n"
                f"⏱ Time: {result.duration:.1f}s"
            )

            # Record stats
            await stats.record_download(user_id, result.size)
            logger.info("Pipeline complete for user %d: %s", user_id, result.filename)
            break

        except Exception as exc:
            logger.error("Pipeline attempt %d/%d failed: %s", attempt, Config.MAX_RETRIES, exc)

            if attempt < Config.MAX_RETRIES:
                await status_msg.edit_text(
                    f"⚠️ Attempt {attempt} failed: `{exc}`\n\n"
                    f"🔄 Retrying ({attempt + 1}/{Config.MAX_RETRIES})..."
                )
                await asyncio.sleep(3)
                # Clean up partial files before retry
                for f in os.listdir(task_dir):
                    fp = os.path.join(task_dir, f)
                    if os.path.isfile(fp):
                        os.remove(fp)
            else:
                await status_msg.edit_text(
                    f"❌ **Download failed** after {Config.MAX_RETRIES} attempts.\n\n"
                    f"Error: `{exc}`"
                )

    # ── Cleanup ───────────────────────────────────────────────────────
    try:
        shutil.rmtree(task_dir, ignore_errors=True)
        logger.debug("Cleaned up temp dir: %s", task_dir)
    except Exception as exc:
        logger.warning("Cleanup failed for %s: %s", task_dir, exc)


# ── Entry Point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logger.info("Starting URL Uploader Bot...")
    app.run()
