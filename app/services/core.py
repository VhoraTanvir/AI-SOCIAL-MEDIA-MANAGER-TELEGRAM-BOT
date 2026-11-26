"""Phase 1 domain services: users, audit log, automation mode, emergency stop."""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import models as m

MODES = ("manual", "assisted", "full")


async def get_or_create_user(s: AsyncSession, telegram_id: int, username: str | None) -> m.User:
    user = (await s.execute(select(m.User).where(m.User.telegram_id == telegram_id))).scalar_one_or_none()
    if user is None:
        user = m.User(telegram_id=telegram_id, username=username, role="admin")
        s.add(user)
        await s.flush()
        s.add(m.AutomationSettings(user_id=user.id))
    elif username and user.username != username:
        user.username = username
    await s.commit()
    return user


async def get_automation(s: AsyncSession, user_id: int) -> m.AutomationSettings:
    a = (await s.execute(select(m.AutomationSettings).where(m.AutomationSettings.user_id == user_id))).scalar_one_or_none()
    if a is None:
        a = m.AutomationSettings(user_id=user_id)
        s.add(a)
        await s.commit()
    return a


async def audit(s: AsyncSession, action: str, user_id: int | None = None,
                telegram_id: int | None = None, detail: dict | None = None) -> None:
    s.add(m.AuditLog(user_id=user_id, telegram_id=telegram_id, action=action, detail=detail))
    await s.commit()


async def set_mode(s: AsyncSession, user: m.User, mode: str) -> m.AutomationSettings:
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode}")
    a = await get_automation(s, user.id)
    old, a.mode = a.mode, mode
    await s.commit()
    await audit(s, "automation.mode_changed", user.id, user.telegram_id, {"from": old, "to": mode})
    return a


async def set_emergency_stop(s: AsyncSession, user: m.User, stopped: bool) -> m.AutomationSettings:
    """Global kill switch. Every scheduler/worker must check automation_allowed() before acting."""
    a = await get_automation(s, user.id)
    a.emergency_stop = stopped
    await s.commit()
    await audit(s, "automation.emergency_stop" if stopped else "automation.resume", user.id, user.telegram_id)
    return a


async def automation_allowed(s: AsyncSession) -> bool:
    """False if ANY admin has the emergency stop engaged."""
    n = (await s.execute(select(func.count()).select_from(m.AutomationSettings)
                         .where(m.AutomationSettings.emergency_stop.is_(True)))).scalar_one()
    return n == 0


async def dashboard_counts(s: AsyncSession) -> dict[str, int]:
    async def count(model, *where):
        return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()
    return {
        "products": await count(m.Product, m.Product.is_active.is_(True)),
        "connected_accounts": await count(m.ConnectedAccount, m.ConnectedAccount.status == "active"),
        "scheduled_posts": await count(m.ScheduledPost, m.ScheduledPost.status == "scheduled"),
        "pending_approvals": await count(m.ContentDraft, m.ContentDraft.status == "pending_approval"),
        "pending_comments": await count(m.Comment, m.Comment.status == "new"),
    }


async def pending_approvals(s: AsyncSession, limit: int = 10) -> list[m.ContentDraft]:
    q = select(m.ContentDraft).where(m.ContentDraft.status == "pending_approval").order_by(m.ContentDraft.id).limit(limit)
    return list((await s.execute(q)).scalars())


async def cancel_active_tasks(s: AsyncSession, user_id: int) -> int:
    rows = (await s.execute(select(m.BackgroundTask).where(
        m.BackgroundTask.user_id == user_id, m.BackgroundTask.status.in_(("queued", "running"))))).scalars().all()
    for t in rows:
        t.status = "cancelled"
    await s.commit()
    return len(rows)
