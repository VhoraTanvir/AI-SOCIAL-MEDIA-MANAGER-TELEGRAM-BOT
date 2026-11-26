import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.bot.handlers import core as core_handlers
from app.bot.handlers import youtube as youtube_handlers
from app.bot.middlewares import AdminOnlyMiddleware, RateLimitMiddleware
from app.config import get_settings
from app.security import setup_logging

log = logging.getLogger(__name__)


def build_bot() -> Bot:
    token = get_settings().telegram_bot_token
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set.")
    return Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


def build_dispatcher() -> Dispatcher:
    # Module-level routers can only belong to one dispatcher; detach so this can be called again in the same
    # process (webhook lifespan restarts, tests). Relies on aiogram's attribute; aiogram is pinned in requirements.txt.
    for r in (core_handlers.router, youtube_handlers.router):
        r._parent_router = None
    dp = Dispatcher()
    dp.update.outer_middleware(RateLimitMiddleware())
    dp.message.outer_middleware(AdminOnlyMiddleware())
    dp.callback_query.outer_middleware(AdminOnlyMiddleware())
    dp.include_router(core_handlers.router)  # commands first, so /cancel_task etc. work mid-conversation
    dp.include_router(youtube_handlers.router)
    return dp


async def run_polling() -> None:
    setup_logging()
    if not get_settings().admin_ids:
        raise RuntimeError("ADMIN_TELEGRAM_IDS is empty; the bot would reject everyone.")
    bot, dp = build_bot(), build_dispatcher()
    await bot.delete_webhook(drop_pending_updates=False)
    from app.services.youtube_flow import resume_pending_uploads
    try:
        n = await resume_pending_uploads(bot)
        if n:
            log.info("Resumed %s pending upload(s)", n)
    except Exception:
        log.exception("Could not resume pending uploads")
    log.info("Starting long polling")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(run_polling())
