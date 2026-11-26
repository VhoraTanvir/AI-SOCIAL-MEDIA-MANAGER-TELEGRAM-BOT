import os

os.environ.update(DATABASE_URL="sqlite+aiosqlite:///:memory:", ADMIN_TELEGRAM_IDS="111",
                  TELEGRAM_WEBHOOK_SECRET="s3cret", TELEGRAM_BOT_TOKEN="123456:" + "A" * 35,
                  GOOGLE_CLIENT_ID="cid", GOOGLE_CLIENT_SECRET="csecret",
                  PUBLIC_BASE_URL="https://bot.example.com",
                  ENCRYPTION_KEY="Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyMTI=")
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import Base


@pytest_asyncio.fixture
async def factory(tmp_path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with eng.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(eng, expire_on_commit=False)
    await eng.dispose()


@pytest_asyncio.fixture
async def session(factory):
    async with factory() as s:
        yield s
