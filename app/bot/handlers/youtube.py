"""Phase 2: YouTube upload/schedule conversation. Every field is editable before anything is sent to YouTube."""
import html
from datetime import datetime, timezone

import httpx
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.notify import message_notifier
from app.config import get_settings
from app.db import models as m
from app.services import accounts, connect, core, intake, youtube_flow
from app.services.metadata import CATEGORIES, PRIVACY, MetadataDraft, parse_publish_time, parse_tags_input
from app.services.storage import get_storage

router = Router(name="youtube")


class Up(StatesGroup):
    video = State()
    title = State()
    description = State()
    tags = State()
    privacy = State()
    when = State()
    confirm = State()
    edit = State()


def e(x: str) -> str:
    return html.escape(x or "")


async def _connect_prompt(target: Message, telegram_id: int) -> None:
    url, reason = connect.google_connect_url(telegram_id)
    if url:
        await target.answer("Connect your Google account first (opens Google's own sign-in; I never see your password):",
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[B(text="🔗 Connect YouTube", url=url)]]))
    else:
        await target.answer(f"⚠️ {e(reason)}")


async def _begin(msg: Message, state: FSMContext, session: AsyncSession, user: m.User, schedule: bool) -> None:
    acct = await accounts.get_youtube_account(session, user.id)
    if acct is None:
        await _connect_prompt(msg, user.telegram_id)
        return
    await state.clear()
    await state.update_data(schedule=schedule, draft=MetadataDraft().to_dict(), privacy="private")
    await state.set_state(Up.video)
    await msg.answer(
        f"Channel: <b>{e(acct.display_name)}</b>\n\nSend the <b>video</b> (Telegram bots can only receive files up to 20 MB) "
        "or a direct <b>https download link</b> for larger files (Dropbox, S3/R2 presigned URL, your own server). "
        "Google Drive share links aren't supported.\n\n/cancel_task to stop.")


@router.message(Command("upload_youtube"))
async def upload_cmd(msg: Message, state: FSMContext, session: AsyncSession, user: m.User):
    await _begin(msg, state, session, user, False)


@router.message(Command("schedule_youtube"))
async def schedule_cmd(msg: Message, state: FSMContext, session: AsyncSession, user: m.User):
    await _begin(msg, state, session, user, True)


@router.callback_query(F.data.startswith("yt:new:"))
async def new_cb(cb: CallbackQuery, state: FSMContext, session: AsyncSession, user: m.User):
    await cb.answer()
    await _begin(cb.message, state, session, user, cb.data.endswith(":1"))


@router.callback_query(F.data == "yt:connect")
async def connect_cb(cb: CallbackQuery, user: m.User):
    await cb.answer()
    await _connect_prompt(cb.message, user.telegram_id)


# ---- step: video -------------------------------------------------------------------------------
@router.message(Up.video)
async def got_video(msg: Message, state: FSMContext, bot: Bot):
    storage = get_storage()
    status = await msg.answer("⏬ Fetching the video…")
    try:
        f = msg.video or (msg.document if msg.document and (msg.document.mime_type or "").startswith("video/") else None)
        if f is not None:
            name = getattr(f, "file_name", None) or "video.mp4"
            key, size = await intake.download_telegram_video(bot, f.file_id, f.file_size, name, storage)
            info = {"key": key, "size": size, "filename": name, "mime": getattr(f, "mime_type", None) or "video/mp4"}
        elif msg.text and msg.text.strip().startswith("http"):
            info = await intake.download_url(msg.text, storage)
        else:
            await status.edit_text("Please send a video file or an https link to one.")
            return
    except intake.IntakeError as exc:
        await status.edit_text(f"⚠️ {e(str(exc))}")
        return
    except Exception:
        await status.edit_text("⚠️ Couldn't fetch that file. Check the link/file and try again.")
        return
    await state.update_data(storage_key=info["key"], filename=info["filename"], mime=info["mime"], size=info["size"])
    await state.set_state(Up.title)
    await status.edit_text(f"✅ Got {e(info['filename'])} ({info['size'] / 1024**2:.1f} MB).\n\nSend the <b>title</b> (max 100 characters):")


# ---- steps: title / description / tags ----------------------------------------------------------
async def _set_field(state: FSMContext, field_name: str, value) -> list[str]:
    d = MetadataDraft.from_dict((await state.get_data())["draft"])
    setattr(d, field_name, value)
    if field_name == "tags":
        d.tags, d.hashtags = value
    errs = d.validate()
    errs = [x for x in errs if (field_name == "title" and "Title" in x) or (field_name == "description" and "escription" in x)
            or (field_name == "tags" and ("Tags" in x or "hashtag" in x)) or (field_name == "language" and "Language" in x)]
    if not errs:
        await state.update_data(draft=d.to_dict())
    return errs


def _parse(field_name: str, text: str):
    if field_name == "description":
        return "" if text.strip() == "-" else text.strip()
    if field_name == "language":
        return text.strip()
    return text.strip()


async def _apply_text(msg: Message, state: FSMContext, field_name: str) -> list[str]:
    if field_name == "tags":
        tags, hashtags = parse_tags_input("" if msg.text.strip() == "-" else msg.text)
        d = MetadataDraft.from_dict((await state.get_data())["draft"])
        d.tags, d.hashtags = tags, hashtags
        errs = [x for x in d.validate() if "Tags" in x or "hashtag" in x or "<" in x]
        if not errs:
            await state.update_data(draft=d.to_dict())
        return errs
    return await _set_field(state, field_name, _parse(field_name, msg.text or ""))


@router.message(Up.title, F.text, ~F.text.startswith("/"))
async def got_title(msg: Message, state: FSMContext):
    errs = await _apply_text(msg, state, "title")
    if errs:
        await msg.answer("⚠️ " + " ".join(errs) + " Try again:")
        return
    await state.set_state(Up.description)
    await msg.answer("Send the <b>description</b> (or - for none). I won't invent product claims; write exactly what you want shown:")


@router.message(Up.description, F.text, ~F.text.startswith("/"))
async def got_description(msg: Message, state: FSMContext):
    errs = await _apply_text(msg, state, "description")
    if errs:
        await msg.answer("⚠️ " + " ".join(errs) + " Try again:")
        return
    await state.set_state(Up.tags)
    await msg.answer("Send <b>tags</b> separated by commas, and any #hashtags (or - for none).\nExample: <code>python, telegram bot #coding #ai</code>")


@router.message(Up.tags, F.text, ~F.text.startswith("/"))
async def got_tags(msg: Message, state: FSMContext):
    errs = await _apply_text(msg, state, "tags")
    if errs:
        await msg.answer("⚠️ " + " ".join(errs) + " Try again:")
        return
    data = await state.get_data()
    if data["schedule"]:
        await state.set_state(Up.when)
        await msg.answer(f"When should it go public? Send <code>YYYY-MM-DD HH:MM</code> in {get_settings().default_timezone} time.\n"
                         "(YouTube uploads it as private and publishes it at that time.)")
    else:
        await state.set_state(Up.privacy)
        await msg.answer("Choose <b>visibility</b>:", reply_markup=_privacy_kb())


def _privacy_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[B(text=p.capitalize(), callback_data=f"yt:priv:{p}") for p in PRIVACY]])


@router.callback_query(F.data.startswith("yt:priv:"), Up.privacy)
@router.callback_query(F.data.startswith("yt:priv:"), Up.confirm)
async def got_privacy(cb: CallbackQuery, state: FSMContext):
    p = cb.data.split(":")[2]
    if p not in PRIVACY:
        return await cb.answer("Invalid")
    await state.update_data(privacy=p)
    await cb.answer()
    await _show_confirm(cb.message, state, edit=True)


@router.message(Up.when, F.text, ~F.text.startswith("/"))
async def got_when(msg: Message, state: FSMContext):
    try:
        when = parse_publish_time(msg.text, get_settings().default_timezone)
    except ValueError as exc:
        await msg.answer(f"⚠️ {e(str(exc))}")
        return
    await state.update_data(publish_at=when.isoformat())
    await _show_confirm(msg, state)


# ---- confirm / edit -----------------------------------------------------------------------------
def _confirm_kb(schedule: bool, kids: bool) -> InlineKeyboardMarkup:
    last = B(text="⏰ Time", callback_data="yt:e:when") if schedule else B(text="👁 Visibility", callback_data="yt:e:privacy")
    return InlineKeyboardMarkup(inline_keyboard=[
        [B(text="Title", callback_data="yt:e:title"), B(text="Description", callback_data="yt:e:description"),
         B(text="Tags", callback_data="yt:e:tags")],
        [B(text="Category", callback_data="yt:e:category"), B(text="Language", callback_data="yt:e:language"),
         B(text=f"Kids: {'yes' if kids else 'no'}", callback_data="yt:e:kids")],
        [last],
        [B(text="✅ Upload", callback_data="yt:go"), B(text="❌ Cancel", callback_data="yt:cancel")],
    ])


async def _show_confirm(target: Message, state: FSMContext, edit: bool = False) -> None:
    data = await state.get_data()
    d = MetadataDraft.from_dict(data["draft"])
    await state.set_state(Up.confirm)
    when = ""
    if data["schedule"]:
        when = f"\nPublish at: <b>{datetime.fromisoformat(data['publish_at']).astimezone(__import__('zoneinfo').ZoneInfo(get_settings().default_timezone)):%Y-%m-%d %H:%M}</b> ({get_settings().default_timezone})"
    text = (f"<b>Review</b>\nFile: {e(data['filename'])} ({data['size'] / 1024**2:.1f} MB)\n"
            f"Title: <b>{e(d.title)}</b>\nDescription: {e(d.description[:300]) or '—'}\n"
            f"Tags: {e(', '.join(d.tags)) or '—'}\nHashtags: {e(' '.join(d.hashtags)) or '—'}\n"
            f"Category: {CATEGORIES[d.category_id]} · Language: {e(d.language)}\n"
            f"Made for kids: {'yes' if d.made_for_kids else 'no'}\n"
            f"Visibility: <b>{'private until scheduled time' if data['schedule'] else data['privacy']}</b>{when}\n\n"
            "<i>AI-written metadata (thumbnail idea, pinned comment, audience tags) needs an OpenAI key and isn't enabled.</i>")
    kbd = _confirm_kb(data["schedule"], d.made_for_kids)
    if edit:
        try:
            await target.edit_text(text, reply_markup=kbd)
            return
        except Exception:
            pass
    await target.answer(text, reply_markup=kbd)


@router.callback_query(F.data.startswith("yt:e:"), Up.confirm)
async def edit_cb(cb: CallbackQuery, state: FSMContext):
    field_name = cb.data.split(":")[2]
    await cb.answer()
    if field_name == "kids":
        d = MetadataDraft.from_dict((await state.get_data())["draft"])
        d.made_for_kids = not d.made_for_kids
        await state.update_data(draft=d.to_dict())
        return await _show_confirm(cb.message, state, edit=True)
    if field_name == "privacy":
        return await cb.message.edit_text("Choose <b>visibility</b>:", reply_markup=_privacy_kb())
    if field_name == "category":
        rows = [[B(text=name, callback_data=f"yt:cat:{cid}")] for cid, name in CATEGORIES.items()]
        return await cb.message.edit_text("Choose a <b>category</b>:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await state.update_data(editing=field_name)
    await state.set_state(Up.edit)
    hint = {"title": "new title", "description": "new description (- to clear)", "tags": "tags and #hashtags (- to clear)",
            "language": "language code, e.g. en, hi, gu", "when": "new time as YYYY-MM-DD HH:MM"}[field_name]
    await cb.message.answer(f"Send the {hint}:")


@router.callback_query(F.data.startswith("yt:cat:"), Up.confirm)
async def cat_cb(cb: CallbackQuery, state: FSMContext):
    cid = cb.data.split(":")[2]
    if cid not in CATEGORIES:
        return await cb.answer("Invalid")
    d = MetadataDraft.from_dict((await state.get_data())["draft"])
    d.category_id = cid
    await state.update_data(draft=d.to_dict())
    await cb.answer()
    await _show_confirm(cb.message, state, edit=True)


@router.message(Up.edit, F.text, ~F.text.startswith("/"))
async def edit_text(msg: Message, state: FSMContext):
    f = (await state.get_data())["editing"]
    if f == "when":
        try:
            await state.update_data(publish_at=parse_publish_time(msg.text, get_settings().default_timezone).isoformat())
        except ValueError as exc:
            return await msg.answer(f"⚠️ {e(str(exc))}")
    else:
        errs = await _apply_text(msg, state, f)
        if errs:
            return await msg.answer("⚠️ " + " ".join(errs) + " Try again:")
    await _show_confirm(msg, state)


@router.callback_query(F.data == "yt:cancel")
async def cancel_cb(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if data.get("storage_key"):
        await get_storage().delete(data["storage_key"])
    await state.clear()
    await cb.answer("Cancelled")
    await cb.message.edit_text("Cancelled. Nothing was uploaded.", reply_markup=kb.youtube_menu())


@router.callback_query(F.data == "yt:go", Up.confirm)
async def go_cb(cb: CallbackQuery, state: FSMContext, session: AsyncSession, user: m.User):
    data = await state.get_data()
    d = MetadataDraft.from_dict(data["draft"])
    errs = d.validate()
    publish_at = datetime.fromisoformat(data["publish_at"]) if data["schedule"] else None
    if publish_at and (publish_at - datetime.now(timezone.utc)).total_seconds() < 300:
        errs.append("The scheduled time has passed or is too close; edit the time.")
    if errs:
        return await cb.answer(" ".join(errs)[:190], show_alert=True)
    acct = await accounts.get_youtube_account(session, user.id)
    if acct is None:
        await cb.answer("Reconnect Google first.", show_alert=True)
        return await _connect_prompt(cb.message, user.telegram_id)
    privacy = "private" if data["schedule"] else data["privacy"]
    video = await youtube_flow.create_video_record(
        session, account_id=acct.id, key=data["storage_key"], filename=data["filename"], mime=data["mime"],
        size=data["size"], draft=d, privacy=privacy, publish_at=publish_at, chat_id=cb.message.chat.id)
    await core.audit(session, "youtube.upload_confirmed", user.id, user.telegram_id,
                     {"video_id": video.id, "privacy": privacy, "scheduled": bool(publish_at)})
    await state.clear()
    await cb.answer("Starting upload")
    progress = await cb.message.answer("⏳ Queued…")
    youtube_flow.schedule_upload(video.id, message_notifier(progress))


# ---- queue / retry ------------------------------------------------------------------------------
@router.callback_query(F.data == "yt:queue")
async def queue_cb(cb: CallbackQuery, session: AsyncSession, user: m.User):
    await cb.answer()
    acct = await accounts.get_youtube_account(session, user.id)
    rows = []
    if acct:
        rows = (await session.execute(select(m.Video).where(m.Video.account_id == acct.id).order_by(m.Video.id.desc()).limit(10))).scalars().all()
    if not rows:
        return await cb.message.answer("No uploads yet.")
    icon = {"queued": "⏳", "uploading": "⬆️", "uploaded": "✅", "scheduled": "🗓", "failed": "❌", "cancelled": "🚫"}
    lines, buttons = [], []
    for v in rows:
        title = e(((v.metadata_json or {}).get("draft") or {}).get("title", "?"))[:50]
        extra = f" · {v.publish_at:%Y-%m-%d %H:%M} UTC" if v.publish_at and v.status == "scheduled" else ""
        link = f"\nhttps://youtu.be/{v.youtube_video_id}" if v.youtube_video_id else ""
        lines.append(f"{icon.get(v.status, '•')} #{v.id} {title} — {v.status}{extra}{link}")
        if v.status in ("failed", "queued") and v.storage_key:
            buttons.append([B(text=f"🔁 Retry #{v.id}", callback_data=f"yt:retry:{v.id}")])
    await cb.message.answer("<b>Your uploads</b>\n" + "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None)


@router.callback_query(F.data.startswith("yt:retry:"))
async def retry_cb(cb: CallbackQuery, session: AsyncSession, user: m.User):
    vid = int(cb.data.split(":")[2])
    v = await session.get(m.Video, vid)
    acct = await accounts.get_youtube_account(session, user.id)
    if v is None or acct is None or v.account_id != acct.id:
        return await cb.answer("Not found", show_alert=True)
    if v.status not in ("failed", "queued"):
        return await cb.answer(f"Already {v.status}.", show_alert=True)
    v.status, v.error = "queued", None
    await session.commit()
    await cb.answer("Retrying")
    progress = await cb.message.answer("⏳ Resuming…")
    if youtube_flow.schedule_upload(v.id, message_notifier(progress)) is None:
        await progress.edit_text("That upload is already running.")
