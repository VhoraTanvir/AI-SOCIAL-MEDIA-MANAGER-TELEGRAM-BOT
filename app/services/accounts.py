from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import models as m
from app.integrations import google_oauth
from app.security import decrypt, encrypt


class AccountExpired(Exception):
    """Refresh token revoked/expired – the admin must reconnect."""


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def save_google_account(s: AsyncSession, user: m.User, tokens: dict, channel_id: str, title: str) -> m.ConnectedAccount:
    acct = (await s.execute(select(m.ConnectedAccount).where(
        m.ConnectedAccount.user_id == user.id, m.ConnectedAccount.platform == "youtube",
        m.ConnectedAccount.external_id == channel_id))).scalar_one_or_none()
    if acct is None:
        acct = m.ConnectedAccount(user_id=user.id, platform="youtube", external_id=channel_id)
        s.add(acct)
    acct.display_name = title
    acct.access_token_enc = encrypt(tokens["access_token"])
    if tokens.get("refresh_token"):
        acct.refresh_token_enc = encrypt(tokens["refresh_token"])
    acct.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(tokens.get("expires_in", 3600)))
    acct.scopes = (tokens.get("scope") or "").split()
    acct.status = "active"
    await s.commit()
    return acct


async def get_youtube_account(s: AsyncSession, user_id: int) -> m.ConnectedAccount | None:
    q = select(m.ConnectedAccount).where(m.ConnectedAccount.user_id == user_id, m.ConnectedAccount.platform == "youtube",
                                         m.ConnectedAccount.status == "active").order_by(m.ConnectedAccount.id.desc())
    return (await s.execute(q)).scalars().first()


async def valid_access_token(s: AsyncSession, acct: m.ConnectedAccount, http: httpx.AsyncClient, force: bool = False) -> str:
    exp = _aware(acct.token_expires_at)
    if not force and acct.access_token_enc and exp and exp - datetime.now(timezone.utc) > timedelta(seconds=120):
        return decrypt(acct.access_token_enc)
    if not acct.refresh_token_enc:
        acct.status = "expired"
        await s.commit()
        raise AccountExpired("No refresh token stored; reconnect your Google account.")
    cfg = get_settings()
    try:
        tok = await google_oauth.refresh(http, cfg.google_client_id, cfg.google_client_secret, decrypt(acct.refresh_token_enc))
    except google_oauth.OAuthError as exc:
        if exc.invalid_grant:
            acct.status = "expired"
            await s.commit()
            raise AccountExpired("Google rejected the saved login (revoked or expired). Reconnect your account.") from exc
        raise
    acct.access_token_enc = encrypt(tok["access_token"])
    acct.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(tok.get("expires_in", 3600)))
    await s.commit()
    return tok["access_token"]
