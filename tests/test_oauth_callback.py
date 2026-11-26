import httpx
from sqlalchemy import select

from app.api import oauth
from app.api.main import app
from app.db import models as m
from app.security import decrypt
from app.services.oauth_state import make_state


async def _call(path):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        return await c.get(path)


async def test_callback_stores_encrypted_tokens_and_notifies(factory, monkeypatch):
    sent = []
    async def fake_notify(request, chat_id, text): sent.append((chat_id, text))
    async def fake_exchange(*a, **k): return {"access_token": "AT-secret", "refresh_token": "RT-secret", "expires_in": 3600, "scope": "a b"}
    async def fake_channel(http, tok): return "UCabc", "Tanvir Channel"
    monkeypatch.setattr(oauth, "SessionLocal", factory)
    monkeypatch.setattr(oauth, "notify_telegram", fake_notify)
    monkeypatch.setattr(oauth.google_oauth, "exchange_code", fake_exchange)
    monkeypatch.setattr(oauth.google_oauth, "fetch_channel", fake_channel)
    r = await _call(f"/oauth/google/callback?code=abc&state={make_state(111)}")
    assert r.status_code == 200 and "AT-secret" not in r.text and "RT-secret" not in r.text
    async with factory() as s:
        a = (await s.execute(select(m.ConnectedAccount))).scalars().one()
        assert a.access_token_enc != "AT-secret" and decrypt(a.refresh_token_enc) == "RT-secret"
        assert a.external_id == "UCabc" and a.status == "active"
    assert sent and "Tanvir Channel" in sent[0][1] and "RT-secret" not in sent[0][1]


async def test_callback_rejects_bad_state_and_non_admin(factory, monkeypatch):
    monkeypatch.setattr(oauth, "SessionLocal", factory)
    assert (await _call("/oauth/google/callback?code=x&state=forged.abc")).status_code == 400
    assert (await _call("/oauth/google/callback?code=x")).status_code == 400
    assert (await _call(f"/oauth/google/callback?code=x&state={make_state(999)}")).status_code == 403
    async with factory() as s:
        assert (await s.execute(select(m.ConnectedAccount))).first() is None


async def test_callback_without_refresh_token_tells_user_how_to_fix(factory, monkeypatch):
    sent = []
    async def fake_notify(request, chat_id, text): sent.append(text)
    async def fake_exchange(*a, **k): return {"access_token": "AT", "expires_in": 3600}
    monkeypatch.setattr(oauth, "SessionLocal", factory)
    monkeypatch.setattr(oauth, "notify_telegram", fake_notify)
    monkeypatch.setattr(oauth.google_oauth, "exchange_code", fake_exchange)
    r = await _call(f"/oauth/google/callback?code=abc&state={make_state(111)}")
    assert r.status_code == 400 and "permissions" in sent[0]
