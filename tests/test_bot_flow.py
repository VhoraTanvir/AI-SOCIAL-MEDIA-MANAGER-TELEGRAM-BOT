"""Drives the real dispatcher (middlewares + FSM + handlers) with Telegram's HTTP layer mocked."""
import datetime as dt
import itertools

import pytest
from aiogram.client.session.base import BaseSession
from aiogram.types import Chat, Message, Update
from sqlalchemy import select

from app.bot import main as botmain
from app.bot import middlewares as mw
from app.db import models as m
from app.services import accounts, core, intake, youtube_flow

_ids = itertools.count(1)


@pytest.fixture
async def harness(factory, monkeypatch):
    monkeypatch.setattr(mw, "SessionLocal", factory)
    bot, dp = botmain.build_bot(), botmain.build_dispatcher()
    sent = []

    async def fake_call(self, bot_, method, timeout=None):
        sent.append(method)
        return Message(message_id=next(_ids), date=dt.datetime.now(), chat=Chat(id=111, type="private"), text="x").as_(bot_)
    monkeypatch.setattr(BaseSession, "__call__", fake_call)

    class H:
        def text(self, txt, uid=111):
            ent = [{"type": "bot_command", "offset": 0, "length": len(txt.split()[0])}] if txt.startswith("/") else []
            return Update.model_validate({"update_id": next(_ids), "message": {
                "message_id": next(_ids), "date": 1, "chat": {"id": uid, "type": "private"},
                "from": {"id": uid, "is_bot": False, "first_name": "t"}, "text": txt, "entities": ent}}, context={"bot": bot})

        def cb(self, data, uid=111):
            return Update.model_validate({"update_id": next(_ids), "callback_query": {
                "id": str(next(_ids)), "chat_instance": "c", "data": data, "from": {"id": uid, "is_bot": False, "first_name": "t"},
                "message": {"message_id": 5, "date": 1, "chat": {"id": uid, "type": "private"}, "text": "x"}}}, context={"bot": bot})

        async def send(self, upd): await dp.feed_update(bot, upd)

        def texts(self): return [getattr(x, "text", "") or "" for x in sent]
    return H(), sent


async def test_upload_requires_connected_account(harness):
    h, sent = harness
    await h.send(h.text("/upload_youtube"))
    last = h.texts()[-1]
    assert "Connect your Google account" in last
    markup = sent[-1].reply_markup
    assert "accounts.google.com" in markup.inline_keyboard[0][0].url          # real OAuth link, signed state included
    assert "state=" in markup.inline_keyboard[0][0].url and "client_secret" not in markup.inline_keyboard[0][0].url


async def test_full_conversation_edit_and_upload(harness, factory, monkeypatch):
    h, sent = harness
    async with factory() as s:
        u = await core.get_or_create_user(s, 111, "t")
        await accounts.save_google_account(s, u, {"access_token": "a", "refresh_token": "r", "expires_in": 3600}, "UC1", "My Channel")

    async def fake_dl(url, storage, http=None, max_bytes=None):
        return {"key": "videos/x.mp4", "size": 3 * 1024**2, "filename": "clip.mp4", "mime": "video/mp4"}
    monkeypatch.setattr(intake, "download_url", fake_dl)
    started = []
    monkeypatch.setattr(youtube_flow, "schedule_upload", lambda vid, notify, **k: started.append(vid))
    deleted = []
    from app.bot.handlers import youtube as yh
    class FakeStore:
        async def delete(self, k): deleted.append(k)
    monkeypatch.setattr(yh, "get_storage", lambda: FakeStore())

    await h.send(h.text("/upload_youtube")); assert "My Channel" in h.texts()[-1]
    await h.send(h.text("https://files.example.com/clip.mp4")); assert "Send the" in h.texts()[-1] and "title" in h.texts()[-1]
    await h.send(h.text("x" * 150)); assert "100" in h.texts()[-1]                     # validation re-asks
    await h.send(h.text("My Title"))
    await h.send(h.text("Some description"))
    await h.send(h.text("python, bots #coding"))
    assert "visibility" in h.texts()[-1]
    await h.send(h.cb("yt:priv:unlisted"))
    review = h.texts()[-1]
    assert "My Title" in review and "unlisted" in review and "#coding" in review and "OpenAI key" in review
    await h.send(h.cb("yt:e:title")); await h.send(h.text("Better Title"))             # edit a field
    assert "Better Title" in h.texts()[-1]
    await h.send(h.cb("yt:e:kids")); assert "Made for kids: yes" in h.texts()[-1]
    await h.send(h.cb("yt:cat:27")); assert "Education" in h.texts()[-1]
    await h.send(h.cb("yt:go"))
    assert len(started) == 1
    async with factory() as s:
        v = (await s.execute(select(m.Video))).scalars().one()
        assert v.privacy == "unlisted" and v.status == "queued"
        d = v.metadata_json["draft"]
        assert d["title"] == "Better Title" and d["made_for_kids"] is True and d["category_id"] == "27"
        assert d["tags"] == ["python", "bots"] and d["hashtags"] == ["#coding"]
        actions = [a.action for a in (await s.execute(select(m.AuditLog))).scalars()]
        assert "youtube.upload_confirmed" in actions


async def test_schedule_flow_and_past_time_rejected(harness, factory, monkeypatch):
    h, sent = harness
    async with factory() as s:
        u = await core.get_or_create_user(s, 111, "t")
        await accounts.save_google_account(s, u, {"access_token": "a", "refresh_token": "r", "expires_in": 3600}, "UC1", "My Channel")
    async def fake_dl(*a, **k): return {"key": "k", "size": 1024, "filename": "c.mp4", "mime": "video/mp4"}
    monkeypatch.setattr(intake, "download_url", fake_dl)
    await h.send(h.text("/schedule_youtube")); await h.send(h.text("https://f.example.com/c.mp4"))
    await h.send(h.text("T")); await h.send(h.text("-")); await h.send(h.text("-"))
    assert "YYYY-MM-DD HH:MM" in h.texts()[-1]
    await h.send(h.text("2020-01-01 10:00")); assert "future" in h.texts()[-1]
    await h.send(h.text("not a date")); assert "format" in h.texts()[-1]
    future = (dt.datetime.now() + dt.timedelta(days=3)).strftime("%Y-%m-%d %H:%M")
    await h.send(h.text(future)); assert "private until scheduled time" in h.texts()[-1]


async def test_commands_work_mid_conversation_and_cancel_clears(harness, factory):
    h, sent = harness
    async with factory() as s:
        u = await core.get_or_create_user(s, 111, "t")
        await accounts.save_google_account(s, u, {"access_token": "a", "refresh_token": "r", "expires_in": 3600}, "UC1", "C")
    await h.send(h.text("/upload_youtube"))
    await h.send(h.text("/dashboard")); assert "Dashboard" in h.texts()[-1]              # not swallowed as a video answer
    await h.send(h.text("/cancel_task")); assert "Cancelled" in h.texts()[-1]
    await h.send(h.text("hello")); assert "Choose" not in h.texts()[-1]                  # state really cleared: no stray handler


async def test_non_admin_cannot_start_upload(harness):
    h, sent = harness
    await h.send(h.text("/upload_youtube", uid=999))
    assert "private" in h.texts()[-1]
