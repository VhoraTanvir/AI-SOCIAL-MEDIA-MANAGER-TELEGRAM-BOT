from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.main import app
from app.bot.middlewares import AdminOnlyMiddleware, RateLimitMiddleware


def test_health_and_webhook_secret_enforced():
    c = TestClient(app)
    assert c.get("/health").json() == {"status": "ok"}
    assert c.post("/webhook/telegram", json={}).status_code == 403
    assert c.post("/webhook/telegram", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "bad"}).status_code == 403
    # correct secret but bot not configured -> 503, never silently accepted
    assert c.post("/webhook/telegram", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"}).status_code == 503


async def test_non_admin_is_blocked(monkeypatch):
    called = []
    async def handler(e, d): called.append(1)
    class Msg:  # minimal stand-in that is not an aiogram Message
        pass
    # patch audit so no DB is needed
    import app.bot.middlewares as mw
    async def fake_audit(*a, **k): pass
    class FakeSession:
        async def __aenter__(self): return None
        async def __aexit__(self, *a): pass
    monkeypatch.setattr(mw.core, "audit", fake_audit)
    monkeypatch.setattr(mw, "SessionLocal", lambda: FakeSession())
    out = await AdminOnlyMiddleware()(handler, Msg(), {"event_from_user": SimpleNamespace(id=999)})
    assert out is None and not called


async def test_rate_limit():
    rl, n = RateLimitMiddleware(limit=3, window=60), []
    async def handler(e, d): n.append(1)
    for _ in range(5):
        await rl(handler, object(), {"event_from_user": SimpleNamespace(id=1)})
    assert len(n) == 3
