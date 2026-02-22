# 📤 Telegram URL Uploader Bot

Production-grade Telegram bot that downloads files from URLs and uploads them to Telegram. Built with **Pyrogram** (Bot Token mode), **aiohttp**, and **yt-dlp**.

## Features

- **Multi-source downloads**: Direct HTTP/HTTPS, YouTube, Google Drive, Mega, Mediafire, Dropbox, and any yt-dlp platform
- **Smart URL classification**: Automatically picks the best download strategy
- **YouTube format selection**: Interactive inline keyboard with resolution/audio choices
- **Streaming downloads**: Chunked writes to disk — never loads files into RAM
- **Concurrency control**: Up to 2 simultaneous downloads via `asyncio.Semaphore`
- **Real-time progress**: Percentage, speed, ETA, and file size updates every 2s
- **Auto retry**: 2 attempts on failure
- **Rate limiting**: Per-user anti-spam with configurable cooldown
- **Whitelist**: Only authorized user IDs can use the bot
- **Channel forwarding**: Optionally forward uploads to a channel
- **In-memory stats**: Per-user and global download/upload counters
- **Automatic cleanup**: Temp files removed after upload
- **Max 2 GB** file size limit

## Architecture

```
bot.py              ← Entry point, Pyrogram handlers, pipeline
config.py           ← Environment-based configuration
auth.py             ← Whitelist + rate limiter + decorator
queue_manager.py    ← asyncio.Semaphore concurrency control
downloader.py       ← aiohttp streaming + yt-dlp subprocess
uploader.py         ← Pyrogram upload with progress
stats.py            ← In-memory statistics tracker
utils.py            ← URL classifier, formatters, helpers
```

## Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `API_ID` | ✅ | — | Telegram API ID from [my.telegram.org](https://my.telegram.org) |
| `API_HASH` | ✅ | — | Telegram API Hash |
| `BOT_TOKEN` | ✅ | — | Bot token from [@BotFather](https://t.me/BotFather) |
| `ALLOWED_USERS` | ✅ | — | Comma-separated Telegram user IDs |
| `UPLOAD_CHANNEL` | ❌ | — | Channel ID to forward uploads to |
| `MAX_CONCURRENT` | ❌ | `2` | Max simultaneous downloads |
| `RATE_LIMIT_SECONDS` | ❌ | `5` | Cooldown between requests per user |
| `DOWNLOAD_DIR` | ❌ | `/tmp/downloads` | Temp download directory |

## Deployment on Coolify

### Step 1: Create the project

1. In Coolify, click **+ New Resource** → **Docker Compose**
2. Point it to your Git repository, or paste the `docker-compose.yml` content

### Step 2: Set environment variables

In the Coolify service settings, add these environment variables:

```env
API_ID=12345678
API_HASH=your_api_hash_here
BOT_TOKEN=your_bot_token_here
ALLOWED_USERS=123456789,987654321
# UPLOAD_CHANNEL=-1001234567890
```

### Step 3: Deploy

Click **Deploy**. Coolify will build the Docker image and start the bot.

### Step 4: Verify

- Send `/start` to your bot on Telegram
- You should receive the welcome message
- Check logs in Coolify for any errors

### Alternative: Manual Docker deployment

```bash
# Clone the repository
git clone <your-repo-url>
cd UrlUploader

# Create .env file
cp .env.example .env
# Edit .env with your values

# Build and run
docker compose up -d --build

# View logs
docker compose logs -f
```

## Usage

1. **Send a URL** → Bot downloads and uploads it
2. **YouTube links** → Shows format selection keyboard
3. **`/stats`** → View download statistics
4. **`/start`** → Help message

## Requirements

- Python 3.11+
- ffmpeg (included in Docker)
- yt-dlp (installed via pip)
