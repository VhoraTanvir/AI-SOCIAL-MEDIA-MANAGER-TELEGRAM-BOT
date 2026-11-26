from aiogram.types import InlineKeyboardButton as B
from aiogram.types import InlineKeyboardMarkup


def main_menu(stopped: bool) -> InlineKeyboardMarkup:
    stop_btn = B(text="▶️ Resume automation", callback_data="stop:off") if stopped \
        else B(text="🛑 EMERGENCY STOP", callback_data="stop:on")
    return InlineKeyboardMarkup(inline_keyboard=[
        [B(text="📊 Dashboard", callback_data="nav:dashboard"), B(text="✅ Approvals", callback_data="nav:approvals")],
        [B(text="▶️ YouTube", callback_data="nav:youtube"), B(text="📸 Instagram", callback_data="nav:instagram")],
        [B(text="📢 Telegram channel", callback_data="nav:telegram"), B(text="🛍 Products", callback_data="nav:products")],
        [B(text="🗓 Calendar", callback_data="nav:calendar"), B(text="🤖 Automation", callback_data="nav:automation")],
        [B(text="🔗 Connect accounts", callback_data="nav:connect")],
        [stop_btn],
    ])


def automation_menu(mode: str, stopped: bool) -> InlineKeyboardMarkup:
    def label(key, text):
        return f"{'✅ ' if mode == key else ''}{text}"
    stop_btn = B(text="▶️ Resume automation", callback_data="stop:off") if stopped \
        else B(text="🛑 EMERGENCY STOP", callback_data="stop:on")
    return InlineKeyboardMarkup(inline_keyboard=[
        [B(text=label("manual", "Manual"), callback_data="mode:manual")],
        [B(text=label("assisted", "Assisted"), callback_data="mode:assisted")],
        [B(text=label("full", "Full automation"), callback_data="mode:full")],
        [stop_btn],
        [B(text="⬅️ Menu", callback_data="nav:menu")],
    ])


def youtube_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [B(text="⬆️ Upload now", callback_data="yt:new:0"), B(text="🗓 Schedule", callback_data="yt:new:1")],
        [B(text="📋 My uploads", callback_data="yt:queue"), B(text="🔗 Reconnect Google", callback_data="yt:connect")],
        [B(text="⬅️ Menu", callback_data="nav:menu")],
    ])
