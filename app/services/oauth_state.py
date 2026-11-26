"""Signed, expiring OAuth `state` binding a Google consent flow to one Telegram admin (CSRF protection)."""
import base64
import hashlib
import hmac
import secrets
import time

from app.config import get_settings


class InvalidState(Exception):
    pass


def _key() -> bytes:
    k = get_settings().encryption_key
    if not k:
        raise RuntimeError("ENCRYPTION_KEY is not set.")
    return hashlib.sha256(b"oauth-state:" + k.encode()).digest()


def _sign(payload: str) -> str:
    return hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()


def make_state(telegram_id: int, ttl: int = 600, now: float | None = None) -> str:
    payload = f"{telegram_id}:{int((now or time.time()) + ttl)}:{secrets.token_urlsafe(8)}"
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + _sign(payload)


def read_state(state: str, now: float | None = None) -> int:
    try:
        b64, sig = state.rsplit(".", 1)
        payload = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode()
        tg_id, exp, _nonce = payload.split(":")
    except Exception as exc:
        raise InvalidState("malformed state") from exc
    if not hmac.compare_digest(sig, _sign(payload)):
        raise InvalidState("bad signature")
    if (now or time.time()) > int(exp):
        raise InvalidState("expired")
    return int(tg_id)
