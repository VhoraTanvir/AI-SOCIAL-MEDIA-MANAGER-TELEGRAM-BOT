import logging
import time
from collections import defaultdict, deque

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from app.config import get_settings
from app.db.session import SessionLocal
from app.services import core

log = logging.getLogger(__name__)


class AdminOnlyMiddleware(BaseMiddleware):
    """Rejects everyone not in ADMIN_TELEGRAM_IDS and injects `user` + `session` for admins."""

    async def __call__(self, handler, event, data):
        from_user = data.get("event_from_user")
        if from_user is None:
            return None
        if from_user.id not in get_settings().admin_ids:
            log.warning("Blocked non-admin telegram_id=%s", from_user.id)
            async with SessionLocal() as s:
                await core.audit(s, "auth.denied", telegram_id=from_user.id)
            if isinstance(event, Message):
                await event.answer("⛔ This bot is private.")
            elif isinstance(event, CallbackQuery):
                await event.answer("Not authorised", show_alert=True)
            return None
        async with SessionLocal() as s:
            data["session"] = s
            data["user"] = await core.get_or_create_user(s, from_user.id, from_user.username)
            return await handler(event, data)


class RateLimitMiddleware(BaseMiddleware):
    """Sliding window per user. In-memory for a single process; move to Redis if you scale out."""

    def __init__(self, limit: int = 20, window: float = 10.0):
        self.limit, self.window = limit, window
        self.hits: dict[int, deque] = defaultdict(deque)

    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if u is None:
            return await handler(event, data)
        now, q = time.monotonic(), self.hits[u.id]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return None
        q.append(now)
        return await handler(event, data)
