# AI Social Media Manager – Telegram Bot

Status: **Phase 1 of 8 complete** (see docs/ARCHITECTURE.md). YouTube, Instagram, Telegram-channel, product and AI features are NOT implemented yet; the bot says so instead of pretending.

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
