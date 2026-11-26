import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.db import models as m
from app.security import decrypt, encrypt
from app.services import accounts, core, youtube_flow
from app.services.metadata import MetadataDraft
from app.services.storage import LocalStorage
from tests.fake_youtube import FakeYouTube

CH = 256 * 1024
DATA = os.urandom(CH + 500)


async def nosleep(_): pass


class Notes:
    def __init__(self): self.items = []
    async def __call__(self, text, final=False, retry=None): self.items.append((text, final, retry))
    @property
    def finals(self): return [i for i in self.items if i[1]]


async def make_video(factory, tmp_path, *, publish_at=None, privacy="public", expires=3600, refresh=True, put_file=True, access="tok", refresh_tok="ref"):
    st = LocalStorage(str(tmp_path / "store"))
    if put_file:
        src = tmp_path / "v.bin"; src.write_bytes(DATA)
        await st.save_file("videos/v.bin", str(src))
    async with factory() as s:
        u = await core.get_or_create_user(s, 111, "t")
        a = await accounts.save_google_account(s, u, {"access_token": access, "refresh_token": refresh_tok if refresh else None,
                                                      "expires_in": expires}, "UC1", "My Channel")
        v = await youtube_flow.create_video_record(
            s, account_id=a.id, key="videos/v.bin", filename="v.mp4", mime="video/mp4", size=len(DATA),
            draft=MetadataDraft(title="Hello", description="d", tags=["a"], hashtags=["#x"]), privacy=privacy,
            publish_at=publish_at, chat_id=111)
        return v.id, st


async def run(factory, st, fy, vid, notes, **kw):
    async with httpx.AsyncClient(transport=fy.transport()) as http:
        await youtube_flow.run_upload(vid, notes, http=http, storage=st, session_factory=factory, sleep=nosleep, chunk_size=CH, **kw)


async def test_success_public_cleans_up_and_records(factory, tmp_path):
    vid, st = await make_video(factory, tmp_path)
    fy, notes = FakeYouTube(applied_privacy="public"), Notes()
    await run(factory, st, fy, vid, notes)
    async with factory() as s:
        v = await s.get(m.Video, vid)
        assert v.status == "uploaded" and v.youtube_video_id == "VID123" and v.upload_session_uri_enc is None
        assert bytes(fy.received) == DATA
        hist = (await s.execute(select(m.PublishingHistory))).scalars().all()
        assert len(hist) == 1 and hist[0].success and hist[0].url == "https://youtu.be/VID123"
    assert not await st.exists("videos/v.bin")           # storage freed after success
    assert "youtu.be/VID123" in notes.finals[-1][0] and "⚠️" not in notes.finals[-1][0]
    body = fy.init_bodies[0]
    assert body["status"]["privacyStatus"] == "public" and body["snippet"]["title"] == "Hello"


async def test_scheduled_uses_private_plus_publishAt(factory, tmp_path):
    when = datetime.now(timezone.utc) + timedelta(days=2)
    vid, st = await make_video(factory, tmp_path, publish_at=when, privacy="private")
    fy, notes = FakeYouTube(), Notes()
    await run(factory, st, fy, vid, notes)
    s = fy.init_bodies[0]["status"]
    assert s["privacyStatus"] == "private" and s["publishAt"].endswith("Z")
    async with factory() as ses:
        assert (await ses.get(m.Video, vid)).status == "scheduled"
    assert "will publish" in notes.finals[-1][0]


async def test_warns_when_youtube_forces_private(factory, tmp_path):
    vid, st = await make_video(factory, tmp_path, privacy="public")
    notes = Notes()
    await run(factory, st, FakeYouTube(applied_privacy="private"), vid, notes)  # unaudited API project behaviour
    assert "locked to private" in notes.finals[-1][0]


async def test_quota_failure_is_reported_honestly_and_retry_resumes(factory, tmp_path):
    vid, st = await make_video(factory, tmp_path)
    fy, notes = FakeYouTube(), Notes()
    fy.fail_next = ["quota"]
    await run(factory, st, fy, vid, notes)
    async with factory() as s:
        v = await s.get(m.Video, vid)
        assert v.status == "failed" and "quota" in v.error
        assert v.upload_session_uri_enc is not None                      # session kept for resume
    text, final, retry = notes.finals[-1]
    assert text.startswith("❌") and retry == vid
    assert await st.exists("videos/v.bin")                                # file kept so Retry works
    async with factory() as s:                                            # user presses Retry
        v = await s.get(m.Video, vid); v.status = "queued"; await s.commit()
    notes2 = Notes()
    await run(factory, st, fy, vid, notes2)
    async with factory() as s:
        assert (await s.get(m.Video, vid)).status == "uploaded"
    assert len([1 for m_, u in fy.requests if m_ == "POST" and "upload/youtube" in u]) == 1  # no second session; resumed
    assert bytes(fy.received) == DATA


async def test_expired_token_is_refreshed_before_upload(factory, tmp_path, monkeypatch):
    vid, st = await make_video(factory, tmp_path, expires=10)   # within the 120s refresh window
    calls = []
    async def fake_refresh(http, cid, cs, rt):
        calls.append(rt); return {"access_token": "fresh", "expires_in": 3600}
    monkeypatch.setattr(accounts.google_oauth, "refresh", fake_refresh)
    fy, notes = FakeYouTube(), Notes()
    await run(factory, st, fy, vid, notes)
    assert calls == ["ref"]
    async with factory() as s:
        a = (await s.execute(select(m.ConnectedAccount))).scalars().one()
        assert decrypt(a.access_token_enc) == "fresh" and "fresh" not in a.access_token_enc


async def test_revoked_login_marks_account_expired_no_retry_button(factory, tmp_path, monkeypatch):
    vid, st = await make_video(factory, tmp_path, expires=10)
    async def bad_refresh(*a):
        raise accounts.google_oauth.OAuthError("invalid_grant", invalid_grant=True)
    monkeypatch.setattr(accounts.google_oauth, "refresh", bad_refresh)
    notes = Notes()
    await run(factory, st, FakeYouTube(), vid, notes)
    async with factory() as s:
        assert (await s.execute(select(m.ConnectedAccount))).scalars().one().status == "expired"
        assert (await s.get(m.Video, vid)).status == "failed"
    assert notes.finals[-1][2] is None and "Reconnect" in notes.finals[-1][0]


async def test_lost_file_after_restart_fails_cleanly(factory, tmp_path):
    vid, st = await make_video(factory, tmp_path, put_file=False)
    notes = Notes()
    await run(factory, st, FakeYouTube(), vid, notes)
    async with factory() as s:
        assert (await s.get(m.Video, vid)).status == "failed"
    assert "send it again" in notes.finals[-1][0]


async def test_tokens_and_session_uri_never_leak_into_messages_or_errors(factory, tmp_path):
    vid, st = await make_video(factory, tmp_path, access="SECRET-ACCESS-123", refresh_tok="SECRET-REFRESH-456")
    fy, notes = FakeYouTube(), Notes(); fy.fail_next = ["quota"]
    await run(factory, st, fy, vid, notes)
    blob = " ".join(t for t, *_ in notes.items)
    async with factory() as s:
        v = await s.get(m.Video, vid)
        blob += " " + (v.error or "")
        assert "upload.fake" not in (v.upload_session_uri_enc or "")      # stored encrypted
    for secret in ("SECRET-ACCESS-123", "SECRET-REFRESH-456", "upload.fake", "Bearer"):
        assert secret not in blob


async def test_resume_pending_respects_emergency_stop(factory, monkeypatch):
    async with factory() as s:
        u = await core.get_or_create_user(s, 111, "t")
        await core.set_emergency_stop(s, u, True)
    started = []
    monkeypatch.setattr(youtube_flow, "schedule_upload", lambda *a, **k: started.append(a))
    assert await youtube_flow.resume_pending_uploads(object(), session_factory=factory) == 0 and not started
