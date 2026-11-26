from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.db import models as m
from app.services import core

router = Router(name="core")

PHASES = {  # honest status: commands that exist in the spec but are not built yet
    "upload_youtube": "Phase 2", "schedule_youtube": "Phase 2", "youtube_comments": "Phase 3",
    "telegram_post": "Phase 4", "instagram_post": "Phase 5", "instagram_reel": "Phase 5",
    "add_product": "Phase 6", "products": "Phase 6", "promote": "Phase 6",
    "content_calendar": "Phase 7", "analytics": "Phase 7", "auto_reply": "Phase 3",
}

HELP = (
    "<b>AI Social Media Manager</b>\n\n"
    "Available now (Phase 1):\n"
    "/start – main menu\n/dashboard – overview\n/automation_settings – mode + STOP\n"
    "/pending_approvals – items waiting for you\n/connect_accounts – how account linking works\n"
    "/cancel_task – cancel your running/queued tasks\n\n"
    "Planned (not built yet): /upload_youtube /schedule_youtube /youtube_comments /telegram_post "
    "/instagram_post /instagram_reel /add_product /products /promote /content_calendar /analytics /auto_reply"
)


async def _stopped(s: AsyncSession, user: m.User) -> bool:
    return (await core.get_automation(s, user.id)).emergency_stop


async def render_dashboard(s: AsyncSession) -> str:
    c = await core.dashboard_counts(s)
    allowed = await core.automation_allowed(s)
    return (
        "<b>Dashboard</b>\n"
        f"Automation: {'🟢 running' if allowed else '🛑 STOPPED'}\n"
        f"Connected accounts: {c['connected_accounts']}\nScheduled posts: {c['scheduled_posts']}\n"
        f"Pending approvals: {c['pending_approvals']}\nPending comments: {c['pending_comments']}\n"
        f"Products: {c['products']}\n\n"
        "<i>Platform analytics (views, reach, subscribers) arrive in Phase 7, from official APIs only.</i>"
    )


async def render_automation(s: AsyncSession, user: m.User):
    a = await core.get_automation(s, user.id)
    text = (f"<b>Automation</b>\nMode: <b>{a.mode}</b>\nEmergency stop: {'🛑 ON' if a.emergency_stop else 'off'}\n\n"
            "Manual: you approve everything.\nAssisted: you approve publishing; enabled low-risk tasks run alone.\n"
            "Full: approved categories publish automatically (deletes, sensitive or financial/legal posts "
            "always still need your confirmation).")
    return text, kb.automation_menu(a.mode, a.emergency_stop)


@router.message(Command("start"))
async def start(msg: Message, session: AsyncSession, user: m.User):
    await core.audit(session, "bot.start", user.id, user.telegram_id)
    await msg.answer("👋 <b>Welcome back.</b> Choose an action:", reply_markup=kb.main_menu(await _stopped(session, user)))


@router.message(Command("help"))
async def help_(msg: Message):
    await msg.answer(HELP)


@router.message(Command("dashboard"))
async def dashboard(msg: Message, session: AsyncSession):
    await msg.answer(await render_dashboard(session))


@router.message(Command("automation_settings"))
async def automation(msg: Message, session: AsyncSession, user: m.User):
    text, markup = await render_automation(session, user)
    await msg.answer(text, reply_markup=markup)


@router.message(Command("pending_approvals"))
async def approvals(msg: Message, session: AsyncSession):
    items = await core.pending_approvals(session)
    if not items:
        await msg.answer("✅ Nothing is waiting for approval.")
        return
    lines = [f"#{d.id} · {d.platform}/{d.kind}" for d in items]
    await msg.answer("<b>Pending approvals</b>\n" + "\n".join(lines))


@router.message(Command("connect_accounts"))
async def connect(msg: Message):
    await msg.answer(
        "Accounts connect through OAuth 2.0 in your browser (Google for YouTube, Meta for Instagram). "
        "You will never send passwords or tokens to this bot.\n\n"
        "OAuth connection flows arrive in Phase 2 (YouTube) and Phase 5 (Instagram). "
        "For the Telegram channel (Phase 4), add this bot as a channel admin with only 'Post messages' "
        "(plus 'Edit messages' if you want edits).")


@router.message(Command("cancel_task"))
async def cancel(msg: Message, session: AsyncSession, user: m.User):
    n = await core.cancel_active_tasks(session, user.id)
    await core.audit(session, "task.cancel", user.id, user.telegram_id, {"count": n})
    await msg.answer(f"Cancelled {n} task(s)." if n else "You have no active tasks.")


@router.message(Command(*PHASES.keys()))
async def not_yet(msg: Message):
    cmd = (msg.text or "").split()[0].lstrip("/").split("@")[0]
    await msg.answer(f"/{cmd} isn't built yet — it is scheduled for <b>{PHASES.get(cmd, 'a later phase')}</b>. "
                     "Nothing was executed.")


@router.callback_query(F.data.startswith("mode:"))
async def on_mode(cb: CallbackQuery, session: AsyncSession, user: m.User):
    await core.set_mode(session, user, cb.data.split(":", 1)[1])
    text, markup = await render_automation(session, user)
    await cb.message.edit_text(text, reply_markup=markup)
    await cb.answer("Mode updated")


@router.callback_query(F.data.startswith("stop:"))
async def on_stop(cb: CallbackQuery, session: AsyncSession, user: m.User):
    stopped = cb.data.endswith(":on")
    await core.set_emergency_stop(session, user, stopped)
    await cb.message.edit_text(
        "🛑 <b>All scheduled and automated actions are paused.</b>" if stopped else "▶️ Automation resumed.",
        reply_markup=kb.main_menu(stopped))
    await cb.answer("STOP engaged" if stopped else "Resumed", show_alert=stopped)


@router.callback_query(F.data.startswith("nav:"))
async def on_nav(cb: CallbackQuery, session: AsyncSession, user: m.User):
    target = cb.data.split(":", 1)[1]
    if target == "menu":
        await cb.message.edit_text("Choose an action:", reply_markup=kb.main_menu(await _stopped(session, user)))
    elif target == "dashboard":
        await cb.message.edit_text(await render_dashboard(session), reply_markup=kb.main_menu(await _stopped(session, user)))
    elif target == "automation":
        text, markup = await render_automation(session, user)
        await cb.message.edit_text(text, reply_markup=markup)
    elif target == "approvals":
        items = await core.pending_approvals(session)
        body = "\n".join(f"#{d.id} · {d.platform}/{d.kind}" for d in items) or "✅ Nothing is waiting for approval."
        await cb.message.edit_text(f"<b>Pending approvals</b>\n{body}", reply_markup=kb.main_menu(await _stopped(session, user)))
    elif target == "connect":
        await cb.answer("Use /connect_accounts for instructions.", show_alert=True)
        return
    else:
        phase = {"youtube": "Phase 2", "instagram": "Phase 5", "telegram": "Phase 4",
                 "products": "Phase 6", "calendar": "Phase 7"}.get(target, "a later phase")
        await cb.answer(f"Not built yet — scheduled for {phase}.", show_alert=True)
        return
    await cb.answer()
