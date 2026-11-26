from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message


def retry_markup(video_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔁 Retry / resume", callback_data=f"yt:retry:{video_id}")]])


def message_notifier(msg: Message):
    """Progress edits `msg` in place; final results are sent as a NEW message so the phone actually notifies."""
    async def notify(text: str, final: bool = False, retry: int | None = None):
        try:
            if final:
                await msg.answer(text, reply_markup=retry_markup(retry) if retry else None, disable_web_page_preview=False)
            else:
                await msg.edit_text(text)
        except TelegramBadRequest:
            pass  # "message is not modified" etc.
    return notify


def bot_notifier(bot: Bot, chat_id: int | None):
    async def notify(text: str, final: bool = False, retry: int | None = None):
        if not chat_id or not final:
            return
        await bot.send_message(chat_id, text, reply_markup=retry_markup(retry) if retry else None)
    return notify
