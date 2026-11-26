"""FastAPI backend: health check + Telegram webhook (secret-verified). OAuth callbacks land here in Phase 2/5."""
import hmac
import logging
from contextlib import asynccontextmanager

from aiogram.types import Update
from fastapi import FastAPI, Header, HTTPException, Request

from app.bot.main import build_bot, build_dispatcher
from app.api.oauth import router as oauth_router
from app.config import get_settings
from app.security import setup_logging

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    s = get_settings()
    app.state.bot = app.state.dp = None
    if s.telegram_bot_token and s.telegram_webhook_url:
        if not s.telegram_webhook_secret:
            raise RuntimeError("TELEGRAM_WEBHOOK_SECRET is required in webhook mode.")
        app.state.bot, app.state.dp = build_bot(), build_dispatcher()
        await app.state.bot.set_webhook(s.telegram_webhook_url, secret_token=s.telegram_webhook_secret,
                                        allowed_updates=app.state.dp.resolve_used_update_types())
        log.info("Webhook registered")
        from app.services.youtube_flow import resume_pending_uploads
        try:
            n = await resume_pending_uploads(app.state.bot)
            if n:
                log.info("Resumed %s pending upload(s)", n)
        except Exception:
            log.exception("Could not resume pending uploads")
    yield
    if app.state.bot:
        await app.state.bot.session.close()


app = FastAPI(title="AI Social Media Manager", lifespan=lifespan)
app.include_router(oauth_router)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/webhook/telegram")
async def telegram_webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    expected = get_settings().telegram_webhook_secret
    if not expected or not x_telegram_bot_api_secret_token or \
            not hmac.compare_digest(x_telegram_bot_api_secret_token, expected):
        raise HTTPException(status_code=403, detail="invalid secret")
    if getattr(request.app.state, "dp", None) is None:
        raise HTTPException(status_code=503, detail="bot not configured")
    update = Update.model_validate(await request.json(), context={"bot": request.app.state.bot})
    await request.app.state.dp.feed_update(request.app.state.bot, update)
    return {"ok": True}
