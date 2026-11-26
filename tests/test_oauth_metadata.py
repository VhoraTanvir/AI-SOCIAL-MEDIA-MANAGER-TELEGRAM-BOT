from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.integrations import google_oauth
from app.services import oauth_state
from app.services.metadata import (MetadataDraft, build_api_body, parse_publish_time, parse_tags_input)


def test_state_roundtrip_tamper_expiry():
    s = oauth_state.make_state(111)
    assert oauth_state.read_state(s) == 111
    with pytest.raises(oauth_state.InvalidState):
        oauth_state.read_state(s[:-2] + "00")
    with pytest.raises(oauth_state.InvalidState):
        oauth_state.read_state("garbage")
    old = oauth_state.make_state(111, ttl=5, now=1000)
    with pytest.raises(oauth_state.InvalidState):
        oauth_state.read_state(old, now=2000)


def test_auth_url_has_offline_consent_and_scopes():
    u = google_oauth.auth_url("cid", "https://x/cb", "st")
    assert "access_type=offline" in u and "prompt=consent" in u and "youtube.upload" in u and "state=st" in u


async def test_token_exchange_and_invalid_grant():
    def handler(req):
        if b"bad" in req.content:
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        t = await google_oauth.exchange_code(http, "c", "s", "u", "good")
        assert t["refresh_token"] == "r"
        with pytest.raises(google_oauth.OAuthError) as ei:
            await google_oauth.refresh(http, "c", "s", "bad")
        assert ei.value.invalid_grant


def test_metadata_validation():
    ok = MetadataDraft(title="Hello", description="d", tags=["a"], hashtags=["#x"])
    assert ok.validate() == []
    assert MetadataDraft(title="").validate()
    assert MetadataDraft(title="x" * 101).validate()
    assert any("<" in e for e in MetadataDraft(title="a<b").validate())
    assert MetadataDraft(title="t", description="é" * 2600).validate()  # >5000 bytes
    assert MetadataDraft(title="t", category_id="999").validate()
    assert MetadataDraft(title="t", language="english!").validate()
    assert MetadataDraft(title="t", tags=["x" * 300, "y" * 300]).validate()


def test_tags_parsing():
    assert parse_tags_input("python, telegram bot #coding #AI") == (["python", "telegram bot"], ["#coding", "#AI"])
    assert parse_tags_input("") == ([], [])


def test_publish_time_and_body():
    now = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    t = parse_publish_time("2026-12-01 18:30", "Asia/Kolkata", now=now)
    assert t == datetime(2026, 12, 1, 13, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        parse_publish_time("2026-12-01 05:35", "Asia/Kolkata", now=now)  # 5 min ahead
    with pytest.raises(ValueError):
        parse_publish_time("tomorrow", "Asia/Kolkata", now=now)
    body = build_api_body(MetadataDraft(title="T", hashtags=["#a"]), "public", t)
    assert body["status"]["privacyStatus"] == "private" and body["status"]["publishAt"] == "2026-12-01T13:00:00Z"
    assert "#a" in body["snippet"]["description"]
    assert "publishAt" not in build_api_body(MetadataDraft(title="T"), "unlisted", None)["status"]
