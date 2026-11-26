import pytest
from app.db import models as m
from app.security import decrypt, encrypt, redact
from app.services import core


async def test_user_created_once_with_default_manual_mode(session):
    u1 = await core.get_or_create_user(session, 111, "tanvir")
    u2 = await core.get_or_create_user(session, 111, "tanvir")
    assert u1.id == u2.id
    assert (await core.get_automation(session, u1.id)).mode == "manual"


async def test_mode_change_validated_and_audited(session):
    u = await core.get_or_create_user(session, 111, None)
    await core.set_mode(session, u, "assisted")
    assert (await core.get_automation(session, u.id)).mode == "assisted"
    with pytest.raises(ValueError):
        await core.set_mode(session, u, "yolo")
    logs = (await session.execute(m.AuditLog.__table__.select())).all()
    assert any(r.action == "automation.mode_changed" for r in logs)


async def test_emergency_stop_blocks_and_resumes(session):
    u = await core.get_or_create_user(session, 111, None)
    assert await core.automation_allowed(session)
    await core.set_emergency_stop(session, u, True)
    assert not await core.automation_allowed(session)
    await core.set_emergency_stop(session, u, False)
    assert await core.automation_allowed(session)


async def test_cancel_only_active_tasks(session):
    u = await core.get_or_create_user(session, 111, None)
    session.add_all([m.BackgroundTask(kind="a", status="queued", user_id=u.id),
                     m.BackgroundTask(kind="b", status="done", user_id=u.id)])
    await session.commit()
    assert await core.cancel_active_tasks(session, u.id) == 1


def test_encryption_roundtrip_and_redaction():
    assert decrypt(encrypt("refresh-abc")) == "refresh-abc"
    assert "123456789:" not in redact("token 123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA end")
    assert "sk-" not in redact("key sk-abcdefghijklmnopqrstuv")


def test_admin_ids_parse_single_and_multiple(monkeypatch):
    from app.config import Settings
    assert Settings(admin_telegram_ids="111").admin_ids == [111]
    assert Settings(admin_telegram_ids="111, 222").admin_ids == [111, 222]
    assert Settings(admin_telegram_ids="").admin_ids == []
