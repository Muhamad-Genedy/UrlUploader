"""
Download engine — aiohttp streaming for direct files, yt-dlp for platforms.
"""

import os
import re
import time
import json
import asyncio
import logging
from dataclasses import dataclass
from typing import Callable, Awaitable

import aiohttp

from config import Config
from utils import (
    URLType,
    classify_url,
    check_direct_url,
    sanitize_filename,
    format_size,
)

logger = logging.getLogger(__name__)

# Type alias for progress callbacks
ProgressCallback = Callable[[float, float, float, int, str], Awaitable[None]]
# Args: percentage, speed_bytes_per_sec, eta_seconds, total_bytes, stage


@dataclass
class DownloadResult:
    """Result of a download operation."""
    file_path: str
    filename: str
    size: int
    duration: float = 0.0
    thumbnail: str | None = None


# ── Direct HTTP/HTTPS Downloader ──────────────────────────────────────────────

class DirectDownloader:
    """Stream download from a direct HTTP/HTTPS URL via aiohttp."""

    async def download(
        self,
        url: str,
        dest_dir: str,
        progress_cb: ProgressCallback | None = None,
        filename: str | None = None,
    ) -> DownloadResult:
        """
        Download a file by streaming chunks to disk.
        Never loads the full file into RAM.
        """
        os.makedirs(dest_dir, exist_ok=True)
        start_time = time.monotonic()
        last_progress = 0.0
        downloaded = 0

        timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=60)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, allow_redirects=True) as resp:
                resp.raise_for_status()

                total_size = int(resp.headers.get("Content-Length", 0))

                # Validate file size
                if total_size > Config.MAX_FILE_SIZE:
                    raise ValueError(
                        f"File too large: {format_size(total_size)} "
                        f"(max {format_size(Config.MAX_FILE_SIZE)})"
                    )

                # Determine filename
                if not filename:
                    cd = resp.headers.get("Content-Disposition", "")
                    if "filename" in cd:
                        match = re.search(r'filename="?([^";]+)"?', cd)
                        filename = sanitize_filename(match.group(1)) if match else None

                if not filename:
                    from urllib.parse import urlparse, unquote
                    path = urlparse(str(resp.url)).path
                    filename = sanitize_filename(unquote(os.path.basename(path)) or "download")

                file_path = os.path.join(dest_dir, filename)

                # Stream chunks to disk
                with open(file_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(Config.CHUNK_SIZE):
                        f.write(chunk)
                        downloaded += len(chunk)

                        # Progress update (throttled)
                        now = time.monotonic()
                        if progress_cb and (now - last_progress >= Config.PROGRESS_INTERVAL):
                            elapsed = now - start_time
                            speed = downloaded / elapsed if elapsed > 0 else 0
                            eta = (total_size - downloaded) / speed if speed > 0 else 0
                            pct = (downloaded / total_size * 100) if total_size else 0
                            await progress_cb(pct, speed, eta, total_size, "📥 Downloading")
                            last_progress = now

        duration = time.monotonic() - start_time
        actual_size = os.path.getsize(file_path)

        logger.info(
            "Direct download complete: %s (%s in %.1fs)",
            filename, format_size(actual_size), duration,
        )

        return DownloadResult(
            file_path=file_path,
            filename=filename,
            size=actual_size,
            duration=duration,
        )


# ── yt-dlp Downloader ────────────────────────────────────────────────────────

class YtDlpDownloader:
    """Download via yt-dlp (YouTube, platforms, fallback)."""

    async def get_formats(self, url: str) -> list[dict]:
        """
        Extract available formats from a URL.
        Returns a list of format dicts with id, ext, resolution, filesize, note.
        """
        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--dump-json",
            "--flat-playlist",
            "--no-download",
            url,
        ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()

        if proc.returncode != 0:
            err = stderr.decode(errors="replace").strip()
            raise RuntimeError(f"yt-dlp format extraction failed: {err}")

        info = json.loads(stdout.decode(errors="replace"))
        formats_raw = info.get("formats", [])

        formats = []
        seen = set()

        for f in formats_raw:
            fmt_id = f.get("format_id", "")
            ext = f.get("ext", "")
            height = f.get("height")
            acodec = f.get("acodec", "none")
            vcodec = f.get("vcodec", "none")
            filesize = f.get("filesize") or f.get("filesize_approx") or 0

            # Skip formats larger than max
            if filesize and filesize > Config.MAX_FILE_SIZE:
                continue

            # Video with audio
            if height and vcodec != "none" and acodec != "none":
                label = f"{height}p"
                if label not in seen:
                    seen.add(label)
                    formats.append({
                        "id": fmt_id,
                        "ext": ext,
                        "resolution": label,
                        "filesize": filesize,
                        "note": f.get("format_note", ""),
                        "type": "video",
                    })
            # Video-only (will need merge)
            elif height and vcodec != "none":
                label = f"{height}p"
                if label not in seen:
                    seen.add(label)
                    formats.append({
                        "id": fmt_id,
                        "ext": ext,
                        "resolution": label,
                        "filesize": filesize,
                        "note": f.get("format_note", ""),
                        "type": "video",
                    })

        # Sort by resolution (highest first)
        formats.sort(key=lambda x: int(x["resolution"].replace("p", "")), reverse=True)

        # Add title and duration info
        for fmt in formats:
            fmt["title"] = info.get("title", "video")
            fmt["duration"] = info.get("duration", 0)

        return formats

    async def download(
        self,
        url: str,
        dest_dir: str,
        format_id: str | None = None,
        audio_only: bool = False,
        progress_cb: ProgressCallback | None = None,
    ) -> DownloadResult:
        """
        Download a URL via yt-dlp subprocess.
        Parses progress from stdout in real-time.
        """
        os.makedirs(dest_dir, exist_ok=True)
        start_time = time.monotonic()
        output_template = os.path.join(dest_dir, "%(title).150B.%(ext)s")

        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--newline",
            "--progress-template", "%(progress._percent_str)s %(progress._speed_str)s %(progress._eta_str)s %(progress._total_bytes_estimate_str)s",
            "-o", output_template,
            "--max-filesize", str(Config.MAX_FILE_SIZE),
            "--no-playlist",
            "--merge-output-format", "mp4",
            "--ffmpeg-location", "/usr/bin/ffmpeg",
        ]

        if audio_only:
            cmd.extend(["--extract-audio", "--audio-format", "mp3", "--audio-quality", "0"])
        elif format_id:
            # Request specific format + best audio, merged to mp4
            cmd.extend(["-f", f"{format_id}+bestaudio/best"])
        else:
            cmd.extend(["-f", "bestvideo+bestaudio/best"])

        cmd.append(url)

        logger.info("yt-dlp command: %s", " ".join(cmd))

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        last_progress = 0.0
        total_size = 0

        # Parse progress output
        async for line_bytes in proc.stdout:
            line = line_bytes.decode(errors="replace").strip()
            if not line:
                continue

            # Parse progress template output
            if progress_cb and "%" in line:
                now = time.monotonic()
                if now - last_progress >= Config.PROGRESS_INTERVAL:
                    parsed = self._parse_progress(line)
                    if parsed:
                        pct, speed, eta, size = parsed
                        total_size = size
                        await progress_cb(pct, speed, eta, size, "📥 Downloading")
                        last_progress = now

        await proc.wait()

        if proc.returncode != 0:
            stderr = await proc.stderr.read()
            err = stderr.decode(errors="replace").strip()
            raise RuntimeError(f"yt-dlp download failed (exit {proc.returncode}): {err}")

        # Find the downloaded file
        downloaded_file = self._find_downloaded_file(dest_dir)
        if not downloaded_file:
            raise FileNotFoundError("yt-dlp produced no output file")

        actual_size = os.path.getsize(downloaded_file)
        filename = os.path.basename(downloaded_file)
        duration = time.monotonic() - start_time

        logger.info(
            "yt-dlp download complete: %s (%s in %.1fs)",
            filename, format_size(actual_size), duration,
        )

        return DownloadResult(
            file_path=downloaded_file,
            filename=filename,
            size=actual_size,
            duration=duration,
        )

    @staticmethod
    def _parse_progress(line: str) -> tuple[float, float, float, int] | None:
        """Parse yt-dlp progress template output."""
        try:
            parts = line.split()
            if len(parts) < 4:
                return None

            pct_str = parts[0].replace("%", "").strip()
            pct = float(pct_str) if pct_str.replace(".", "").replace("-", "").isdigit() else 0

            speed = _parse_rate(parts[1])
            eta = _parse_seconds(parts[2])
            size = _parse_size(parts[3])

            return pct, speed, eta, size
        except (ValueError, IndexError):
            return None

    @staticmethod
    def _find_downloaded_file(dest_dir: str) -> str | None:
        """Find the most recently created file in dest_dir."""
        files = []
        for fname in os.listdir(dest_dir):
            fpath = os.path.join(dest_dir, fname)
            if os.path.isfile(fpath) and not fname.endswith((".part", ".ytdl", ".temp")):
                files.append((os.path.getmtime(fpath), fpath))

        if not files:
            return None
        files.sort(reverse=True)
        return files[0][1]


# ── Smart Downloader (Facade) ────────────────────────────────────────────────

class SmartDownloader:
    """
    Facade that picks the right downloader based on URL classification.
    Falls back to yt-dlp if direct download fails.
    """

    def __init__(self) -> None:
        self._direct = DirectDownloader()
        self._ytdlp = YtDlpDownloader()

    async def download(
        self,
        url: str,
        dest_dir: str,
        url_type: URLType | None = None,
        format_id: str | None = None,
        audio_only: bool = False,
        progress_cb: ProgressCallback | None = None,
    ) -> DownloadResult:
        """Download a URL using the best strategy."""
        if url_type is None:
            url_type = classify_url(url)

        # Direct download path
        if url_type == URLType.DIRECT:
            try:
                # Validate size via HEAD first
                is_direct, content_length, filename = await check_direct_url(url)
                if is_direct:
                    if content_length > Config.MAX_FILE_SIZE:
                        raise ValueError(
                            f"File too large: {format_size(content_length)} "
                            f"(max {format_size(Config.MAX_FILE_SIZE)})"
                        )
                    return await self._direct.download(
                        url, dest_dir, progress_cb, filename
                    )
            except Exception as exc:
                logger.warning("Direct download failed, falling back to yt-dlp: %s", exc)
                # Fall through to yt-dlp

        # yt-dlp path (YouTube, GDrive, platforms, fallback)
        return await self._ytdlp.download(
            url, dest_dir, format_id, audio_only, progress_cb
        )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _parse_rate(s: str) -> float:
    """Parse yt-dlp speed string like '1.5MiB/s' to bytes/sec."""
    s = s.strip().lower()
    if s in ("unknown", "n/a", "~"):
        return 0
    match = re.match(r"([\d.]+)\s*(gib|mib|kib|b)", s)
    if not match:
        return 0
    value = float(match.group(1))
    unit = match.group(2)
    multipliers = {"b": 1, "kib": 1024, "mib": 1024**2, "gib": 1024**3}
    return value * multipliers.get(unit, 1)


def _parse_seconds(s: str) -> float:
    """Parse yt-dlp ETA string like '00:05:23' to seconds."""
    s = s.strip()
    if s in ("Unknown", "N/A", "~"):
        return 0
    parts = s.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        return float(parts[0])
    except ValueError:
        return 0


def _parse_size(s: str) -> int:
    """Parse yt-dlp size string like '150.5MiB' to bytes."""
    s = s.strip().lower()
    if s in ("unknown", "n/a", "~"):
        return 0
    match = re.match(r"([\d.]+)\s*(gib|mib|kib|b)", s)
    if not match:
        return 0
    value = float(match.group(1))
    unit = match.group(2)
    multipliers = {"b": 1, "kib": 1024, "mib": 1024**2, "gib": 1024**3}
    return int(value * multipliers.get(unit, 1))
