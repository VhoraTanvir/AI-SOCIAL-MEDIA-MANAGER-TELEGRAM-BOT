"""Upload orchestration: persists state in `videos`, runs resumable uploads, retries, notifies. In-process asyncio tasks
(Celery workers arrive with the scheduler in Phase 7); uploads in flight are resumed on restart via resume_pending_uploads()."""
import asyncio
import logging
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import models as m
from app.db.session import SessionLocal
from app.integrations.youtube import CHUNK, AuthExpired, SessionExpired, UploadError, YouTubeUploader
from app.security import decrypt, encrypt, redact
from app.services import accounts, core
from app.services.metadata import MetadataDraft, build_api_body
from app.services.storage import get_storage

log = logging.getLogger(__name__)
_running: set[int] = set()
_tasks: dict[int, asyncio.Task] = {}
ACTIVE = ("queued", "uploading")


async def create_video_record(s: AsyncSession, *, account_id: int, key: str, filename: str, mime: str, size: int,
                              draft: MetadataDraft, privacy: str, publish_at: datetime | None, chat_id: int) -> m.Video:
    v = m.Video(account_id=account_id, storage_key=key, status="queued", privacy=privacy, publish_at=publish_at,
                metadata_json={"draft": draft.to_dict(), "filename": filename, "mime": mime, "size": size, "chat_id": chat_id})
    s.add(v)
    await s.commit()
    return v


def schedule_upload(video_id: int, notify, **deps) -> asyncio.Task | None:
    if video_id in _tasks and not _tasks[video_id].done():
        return None  # duplicate-run prevention
    task = asyncio.create_task(run_upload(video_id, notify, **deps))
    _tasks[video_id] = task
    task.add_done_callback(lambda _t, vid=video_id: _tasks.pop(vid, None))
    return task


def cancel_uploads() -> int:
    n = 0
    for t in list(_tasks.values()):
        if not t.done():
            t.cancel(); n += 1
    return n


async def run_upload(video_id: int, notify, *, http: httpx.AsyncClient | None = None, storage=None,
                     session_factory=SessionLocal, sleep=asyncio.sleep, chunk_size: int = CHUNK) -> None:
    if video_id in _running:
        return
    _running.add(video_id)
    own_http = http is None
    http = http or httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15))
    storage = storage or get_storage()
    try:
        async with session_factory() as s:
            await _do_upload(s, video_id, notify, http, storage, sleep, chunk_size)
    except asyncio.CancelledError:
        async with session_factory() as s2:
            v = await s2.get(m.Video, video_id)
            if v and v.status in ACTIVE:
                v.status = "cancelled"; await s2.commit()
        await notify("🚫 Upload cancelled.", final=True)
        raise
    finally:
        _running.discard(video_id)
        if own_http:
            await http.aclose()


async def _fail(s, v, notify, msg: str, retry: bool = True):
    v.status, v.error = "failed", redact(msg)
    s.add(m.PublishingHistory(platform="youtube", kind="video", success=False, error=v.error))
    await s.commit()
    await core.audit(s, "youtube.upload_failed", detail={"video_id": v.id, "error": v.error})
    await notify(f"❌ Upload failed: {v.error}", final=True, retry=v.id if retry else None)


async def _do_upload(s, video_id, notify, http, storage, sleep, chunk_size):
    v = await s.get(m.Video, video_id)
    if v is None or v.status in ("uploaded", "scheduled", "cancelled"):
        return
    meta = v.metadata_json or {}
    key = v.storage_key
    if not key or not await storage.exists(key):
        return await _fail(s, v, notify, "The video file is no longer in storage (the server restarted and "
                                          "local disk was wiped). Please send it again.", retry=False)
    acct = await s.get(m.ConnectedAccount, v.account_id)
    draft = MetadataDraft.from_dict(meta["draft"])
    body = build_api_body(draft, v.privacy, v.publish_at)
    total = await storage.size(key)
    uploader = YouTubeUploader(http, storage, chunk_size=chunk_size, sleep=sleep)
    v.status = "uploading"; await s.commit()
    last = {"t": 0.0, "pct": -1}

    async def progress(pos, tot):
        v.bytes_uploaded = pos
        await s.commit()
        pct = int(pos * 100 / tot) if tot else 100
        if pct != last["pct"] and (time.monotonic() - last["t"] > 4 or pct == 100):
            last.update(t=time.monotonic(), pct=pct)
            await notify(f"⬆️ Uploading to YouTube… {pct}%")

    auth_retried = restarted = False
    while True:
        try:
            token = await accounts.valid_access_token(s, acct, http, force=auth_retried)
            if not v.upload_session_uri_enc:
                uri = await uploader.start_session(token, body, total, meta.get("mime") or "application/octet-stream")
                v.upload_session_uri_enc, v.bytes_uploaded = encrypt(uri), 0
                await s.commit()
                start = 0
            else:
                uri, start = decrypt(v.upload_session_uri_enc), None  # resuming: ask server for the offset
            resource = await uploader.upload(token, key, uri, total, start=start, on_progress=progress)
            break
        except AuthExpired:
            if auth_retried:
                return await _fail(s, v, notify, "Google keeps rejecting the saved login. Reconnect your account.", retry=False)
            auth_retried = True
        except SessionExpired:
            if restarted:
                return await _fail(s, v, notify, "YouTube dropped the upload session twice. Use Retry.")
            restarted, v.upload_session_uri_enc, v.bytes_uploaded = True, None, 0
            await s.commit()
        except accounts.AccountExpired as exc:
            return await _fail(s, v, notify, str(exc), retry=False)
        except UploadError as exc:
            return await _fail(s, v, notify, str(exc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # unexpected: never leave a video stuck in 'uploading'
            log.exception("Unexpected upload error")
            return await _fail(s, v, notify, f"Unexpected error: {type(exc).__name__}")

    yt_id = resource.get("id")
    applied = (resource.get("status") or {}).get("privacyStatus")
    v.youtube_video_id = yt_id
    v.status = "scheduled" if v.publish_at else "uploaded"
    v.upload_session_uri_enc, v.bytes_uploaded, v.error = None, total, None
    s.add(m.PublishingHistory(platform="youtube", kind="video", external_id=yt_id, url=f"https://youtu.be/{yt_id}", success=True))
    await s.commit()
    await storage.delete(key)
    await core.audit(s, "youtube.upload_done", detail={"video_id": v.id, "youtube_id": yt_id, "privacy": applied})
    expected = "private" if v.publish_at else v.privacy
    msg = f"✅ Uploaded: https://youtu.be/{yt_id}\nPrivacy: {applied or expected}"
    if v.publish_at:
        msg += f"\nYouTube will publish it at {v.publish_at:%Y-%m-%d %H:%M} UTC."
    if applied and applied != expected:
        msg += (f"\n⚠️ You asked for '{expected}' but YouTube set it to '{applied}'. API projects that haven't passed "
                "YouTube's compliance audit are locked to private. See docs/GOOGLE_SETUP.md.")
    await notify(msg, final=True)


async def resume_pending_uploads(bot, session_factory=SessionLocal) -> int:
    """After a restart: continue uploads that were in flight (honours the emergency STOP)."""
    from app.bot.notify import bot_notifier
    async with session_factory() as s:
        if not await core.automation_allowed(s):
            return 0
        vids = (await s.execute(select(m.Video).where(m.Video.status.in_(ACTIVE)))).scalars().all()
        jobs = [(v.id, (v.metadata_json or {}).get("chat_id")) for v in vids]
    for vid, chat_id in jobs:
        schedule_upload(vid, bot_notifier(bot, chat_id))
    return len(jobs)
