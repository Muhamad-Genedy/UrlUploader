"""
Utility functions — URL classification, progress formatting, file helpers.
"""

import re
import os
import logging
from enum import Enum
from urllib.parse import urlparse, unquote

import aiohttp

from config import Config

logger = logging.getLogger(__name__)


# ── URL Classification ────────────────────────────────────────────────────────

class URLType(Enum):
    DIRECT = "direct"
    YOUTUBE = "youtube"
    GDRIVE = "gdrive"
    PLATFORM = "platform"  # yt-dlp handles it


# Compiled patterns for fast matching
_YOUTUBE_RE = re.compile(
    r"(youtube\.com/(watch|shorts|playlist)|youtu\.be/)", re.IGNORECASE
)
_GDRIVE_RE = re.compile(
    r"drive\.google\.com/(file/d/|open\?id=|uc\?)", re.IGNORECASE
)
_PLATFORM_DOMAINS = {
    "mega.nz", "mega.co.nz",
    "mediafire.com", "www.mediafire.com",
    "dropbox.com", "www.dropbox.com", "dl.dropboxusercontent.com",
    "twitter.com", "x.com",
    "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com", "fb.watch",
    "tiktok.com", "www.tiktok.com",
    "vimeo.com",
    "dailymotion.com",
    "soundcloud.com",
    "twitch.tv", "www.twitch.tv",
    "reddit.com", "www.reddit.com",
}

# Extensions that are always direct downloads
_DIRECT_EXTENSIONS = {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz",
    ".pdf", ".doc", ".docx", ".xlsx", ".pptx",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv",
    ".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg",
    ".iso", ".img", ".apk", ".exe", ".msi", ".deb", ".rpm",
    ".torrent",
}


def classify_url(url: str) -> URLType:
    """
    Classify a URL to determine the best download strategy.
    Priority: YouTube > GDrive > known platforms > extension check > PLATFORM fallback.
    """
    if _YOUTUBE_RE.search(url):
        return URLType.YOUTUBE

    if _GDRIVE_RE.search(url):
        return URLType.GDRIVE

    parsed = urlparse(url)
    domain = parsed.netloc.lower().lstrip("www.")

    # Check known platform domains
    if domain in _PLATFORM_DOMAINS or any(d in domain for d in _PLATFORM_DOMAINS):
        return URLType.PLATFORM

    # Check file extension in path
    path = parsed.path.lower()
    ext = os.path.splitext(path)[1]
    if ext in _DIRECT_EXTENSIONS:
        return URLType.DIRECT

    # Default: treat as platform (yt-dlp will try)
    return URLType.PLATFORM


async def check_direct_url(url: str) -> tuple[bool, int, str]:
    """
    HEAD request to check if a URL is a directly downloadable file.
    Returns (is_direct, content_length, filename).
    """
    try:
        async with aiohttp.ClientSession() as session:
            async with session.head(
                url,
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    return False, 0, ""

                content_type = resp.headers.get("Content-Type", "")
                content_length = int(resp.headers.get("Content-Length", 0))
                content_disp = resp.headers.get("Content-Disposition", "")

                # If there's a Content-Disposition with filename, it's a file
                if "filename" in content_disp:
                    filename = _extract_filename_from_cd(content_disp)
                    return True, content_length, filename

                # If content-type is not HTML/text, likely a file
                if content_type and not any(
                    t in content_type
                    for t in ("text/html", "text/plain", "application/json")
                ):
                    filename = sanitize_filename(
                        unquote(os.path.basename(urlparse(url).path)) or "file"
                    )
                    return True, content_length, filename

                return False, 0, ""

    except Exception as exc:
        logger.debug("HEAD request failed for %s: %s", url, exc)
        return False, 0, ""


# ── Progress Formatting ───────────────────────────────────────────────────────

def format_progress(
    percentage: float,
    speed: float,
    eta: float,
    total_size: int,
    stage: str,
) -> str:
    """Format a human-readable progress string for Telegram messages."""
    bar_length = 12
    filled = int(bar_length * percentage / 100)
    bar = "█" * filled + "░" * (bar_length - filled)

    return (
        f"**{stage}**\n\n"
        f"`[{bar}]` {percentage:.1f}%\n"
        f"📦 Size: {format_size(total_size)}\n"
        f"⚡ Speed: {format_size(speed)}/s\n"
        f"⏱ ETA: {format_eta(eta)}"
    )


def format_size(size_bytes: int | float) -> str:
    """Convert bytes to a human-readable string."""
    if size_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    size = float(size_bytes)
    while size >= 1024 and i < len(units) - 1:
        size /= 1024
        i += 1
    return f"{size:.2f} {units[i]}"


def format_eta(seconds: float) -> str:
    """Convert seconds to a human-readable ETA string."""
    if seconds <= 0 or seconds > 86400:
        return "∞"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


# ── File Helpers ──────────────────────────────────────────────────────────────

def sanitize_filename(name: str, max_length: int = 200) -> str:
    """Remove unsafe characters from a filename."""
    # Remove path separators and null bytes
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(". ")
    if not name:
        name = "download"
    return name[:max_length]


def _extract_filename_from_cd(content_disposition: str) -> str:
    """Extract filename from Content-Disposition header."""
    # Try filename*= (RFC 5987)
    match = re.search(r"filename\*=(?:UTF-8''|utf-8'')(.+)", content_disposition, re.IGNORECASE)
    if match:
        return sanitize_filename(unquote(match.group(1).strip("\"' ")))

    # Try filename=
    match = re.search(r'filename="?([^";]+)"?', content_disposition, re.IGNORECASE)
    if match:
        return sanitize_filename(match.group(1).strip())

    return "download"


def extract_url(text: str) -> str | None:
    """Extract the first URL from a text message."""
    match = re.search(r"https?://[^\s<>\"']+", text)
    return match.group(0) if match else None
