"""Google OAuth callback. Tokens are exchanged server-side and stored encrypted; they are never shown anywhere."""
import html
import logging

import httpx
from aiogram import Bot
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.config import get_settings
from app.db.session import SessionLocal
from app.integrations import google_oauth
from app.services import accounts, core
from app.services.oauth_state import InvalidState, read_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/oauth/google")


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><meta name=viewport content='width=device-width'><body style='font-family:sans-serif;"
                        f"max-width:30em;margin:3em auto;padding:0 1em'><h2>{html.escape(title)}</h2><p>{html.escape(body)}</p>",
                        status_code=status)


async def notify_telegram(request: Request, chat_id: int, text: str) -> None:
    bot = getattr(request.app.state, "bot", None)
    own = bot is None
    if own:
        bot = Bot(get_settings().telegram_bot_token)
    try:
        await bot.send_message(chat_id, text)
    except Exception:
        log.warning("Could not notify Telegram after OAuth")
    finally:
        if own:
            await bot.session.close()


@router.get("/callback")
async def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    cfg = get_settings()
    try:
        tg_id = read_state(state or "")
    except InvalidState:
        return _page("Link expired or invalid", "Go back to Telegram and press Connect again.", 400)
    if tg_id not in cfg.admin_ids:
        return _page("Not allowed", "This account is not authorised.", 403)
    if error or not code:
        await notify_telegram(request, tg_id, "Google connection was cancelled. Nothing was changed.")
        return _page("Cancelled", "You can close this tab and return to Telegram.")
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            tokens = await google_oauth.exchange_code(http, cfg.google_client_id, cfg.google_client_secret,
                                                      cfg.google_redirect_uri, code)
            if not tokens.get("refresh_token"):
                await notify_telegram(request, tg_id, "Google didn't return a long-lived login. Remove this app at "
                                      "myaccount.google.com/permissions, then press Connect again.")
                return _page("Almost there", "Google didn't return a long-lived login. Check Telegram for the fix.", 400)
            channel_id, title = await google_oauth.fetch_channel(http, tokens["access_token"])
    except google_oauth.OAuthError as exc:
        await notify_telegram(request, tg_id, f"Connection failed: {exc}")
        return _page("Connection failed", str(exc), 400)
    async with SessionLocal() as s:
        user = await core.get_or_create_user(s, tg_id, None)
        await accounts.save_google_account(s, user, tokens, channel_id, title)
        await core.audit(s, "youtube.connected", user.id, tg_id, {"channel_id": channel_id})
    await notify_telegram(request, tg_id, f"✅ Connected YouTube channel: {title}\nTry /upload_youtube")
    return _page("Connected", f"YouTube channel “{title}” is linked. You can close this tab and return to Telegram.")
