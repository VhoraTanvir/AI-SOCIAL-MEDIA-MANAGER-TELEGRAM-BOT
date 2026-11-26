from app.config import get_settings
from app.integrations import google_oauth
from app.services.oauth_state import make_state


def google_connect_url(telegram_id: int) -> tuple[str | None, str | None]:
    """(url, None) when ready, else (None, human-readable reason)."""
    s = get_settings()
    if not (s.google_client_id and s.google_client_secret):
        return None, "Google isn't configured yet: set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET (see docs/GOOGLE_SETUP.md)."
    if not s.base_url.startswith("https://"):
        return None, "Set PUBLIC_BASE_URL (or TELEGRAM_WEBHOOK_URL) to your public https address; Google requires an https redirect."
    return google_oauth.auth_url(s.google_client_id, s.google_redirect_uri, make_state(telegram_id)), None
