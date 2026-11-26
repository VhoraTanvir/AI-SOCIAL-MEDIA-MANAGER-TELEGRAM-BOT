"""Google OAuth 2.0 (web server flow). Official endpoints only; tokens are never logged."""
from urllib.parse import urlencode

import httpx

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
# upload: videos.insert / thumbnails; force-ssl: comments (Phase 3) – requested now to avoid a second consent.
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl"]


class OAuthError(Exception):
    def __init__(self, message: str, invalid_grant: bool = False):
        super().__init__(message)
        self.invalid_grant = invalid_grant


def auth_url(client_id: str, redirect_uri: str, state: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "include_granted_scopes": "true", "state": state,
    })


async def _token_request(http: httpx.AsyncClient, data: dict) -> dict:
    r = await http.post(TOKEN_URL, data=data)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or "access_token" not in body:
        err = body.get("error", f"http_{r.status_code}")
        raise OAuthError(f"Google token endpoint error: {err}", invalid_grant=(err == "invalid_grant"))
    return body


async def exchange_code(http, client_id, client_secret, redirect_uri, code) -> dict:
    return await _token_request(http, {"code": code, "client_id": client_id, "client_secret": client_secret,
                                       "redirect_uri": redirect_uri, "grant_type": "authorization_code"})


async def refresh(http, client_id, client_secret, refresh_token) -> dict:
    return await _token_request(http, {"refresh_token": refresh_token, "client_id": client_id,
                                       "client_secret": client_secret, "grant_type": "refresh_token"})


async def fetch_channel(http: httpx.AsyncClient, access_token: str) -> tuple[str, str]:
    r = await http.get(CHANNELS_URL, params={"part": "snippet", "mine": "true"},
                       headers={"Authorization": f"Bearer {access_token}"})
    if r.status_code != 200:
        raise OAuthError(f"Could not read your YouTube channel (HTTP {r.status_code}).")
    items = r.json().get("items") or []
    if not items:
        raise OAuthError("This Google account has no YouTube channel.")
    return items[0]["id"], items[0]["snippet"]["title"]
