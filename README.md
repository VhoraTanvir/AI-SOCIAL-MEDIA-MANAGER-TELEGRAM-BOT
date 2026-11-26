# AI Social Media Manager – Telegram Bot

Status: **Phases 1–2 of 8 complete** (YouTube upload/schedule works; AI-generated metadata needs an OpenAI key and is not enabled) (see docs/ARCHITECTURE.md). YouTube comments, Instagram, Telegram-channel, product, calendar and AI features are NOT implemented yet; the bot says so instead of pretending.

## Setup
1. Create a bot with @BotFather; get your numeric user ID from @userinfobot.
2. `cp .env.example .env` and fill `TELEGRAM_BOT_TOKEN`, `ADMIN_TELEGRAM_IDS`, `ENCRYPTION_KEY` (command inside the file).
3. `docker compose up --build` (runs migrations, then `bot` in polling mode).
4. Message your bot `/start`.

Production webhook mode: set `TELEGRAM_WEBHOOK_URL` (https) and `TELEGRAM_WEBHOOK_SECRET`, run only the `api` service behind HTTPS (Caddy/nginx), stop `bot`.

## Local dev & tests
```
pip install -r requirements.txt
DATABASE_URL=sqlite+aiosqlite:///./dev.db alembic upgrade head
python -m app.bot.main
python -m pytest
```

## Connect YouTube
See docs/GOOGLE_SETUP.md (Google Cloud setup, redirect URI, quotas, the unaudited-project private-upload rule).
