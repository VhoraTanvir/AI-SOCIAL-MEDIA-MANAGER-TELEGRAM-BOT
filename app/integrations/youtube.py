"""YouTube Data API v3 resumable upload (videos.insert, uploadType=resumable). Official protocol only.
Survives dropped connections and 5xx by asking the server how many bytes it has and continuing from there."""
import asyncio

import httpx

INIT_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CHUNK = 8 * 1024 * 1024  # must be a multiple of 256 KiB


class UploadError(Exception):
    def __init__(self, message: str, retriable: bool = False):
        super().__init__(message)
        self.retriable = retriable


class AuthExpired(UploadError):
    pass


class SessionExpired(UploadError):
    pass


def _reason(r: httpx.Response) -> str:
    try:
        return r.json()["error"]["errors"][0]["reason"]
    except Exception:
        return ""


def _raise_for(r: httpx.Response) -> None:
    code, reason = r.status_code, _reason(r)
    if code == 401:
        raise AuthExpired("Google access token rejected", retriable=True)
    if code in (404, 410):
        raise SessionExpired("Upload session expired")
    if code == 403 and reason in ("quotaExceeded", "dailyLimitExceeded"):
        raise UploadError("YouTube API daily quota is used up. It resets at midnight Pacific time; retry then.")
    if code == 403 and reason == "uploadLimitExceeded":
        raise UploadError("Your channel hit YouTube's upload limit. Try again later.")
    if code == 403 and reason in ("forbidden", "insufficientPermissions", "youtubeSignupRequired"):
        raise UploadError(f"YouTube refused the upload ({reason}). Reconnect Google and grant all requested permissions.")
    raise UploadError(f"YouTube returned HTTP {code}{': ' + reason if reason else ''}.", retriable=code >= 500 or code == 429)


def _next_pos(r: httpx.Response) -> int:
    rng = r.headers.get("Range")  # "bytes=0-12345"
    return int(rng.split("-")[-1]) + 1 if rng else 0


class YouTubeUploader:
    def __init__(self, http: httpx.AsyncClient, storage, *, chunk_size: int = CHUNK, max_retries: int = 5, sleep=asyncio.sleep):
        assert chunk_size % (256 * 1024) == 0
        self.http, self.storage, self.chunk, self.max_retries, self.sleep = http, storage, chunk_size, max_retries, sleep

    @staticmethod
    def _auth(token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    async def start_session(self, token: str, body: dict, total: int, mime: str) -> str:
        r = await self.http.post(INIT_URL, params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
                                 headers={**self._auth(token), "X-Upload-Content-Length": str(total),
                                          "X-Upload-Content-Type": mime})
        if r.status_code != 200 or "Location" not in r.headers:
            _raise_for(r)
        return r.headers["Location"]

    async def _query(self, token: str, uri: str, total: int):
        r = await self.http.put(uri, headers={**self._auth(token), "Content-Length": "0", "Content-Range": f"bytes */{total}"})
        if r.status_code in (200, 201):
            return "done", r.json()
        if r.status_code == 308:
            return "pos", _next_pos(r)
        _raise_for(r)

    async def upload(self, token: str, key: str, uri: str, total: int, start: int | None = None, on_progress=None) -> dict:
        """Returns the created video resource. start=None means 'ask the server where to resume'."""
        failures = 0
        if start is None:
            kind, val = await self._query(token, uri, total)
            if kind == "done":
                return val
            pos = val
        else:
            pos = start
        while True:
            if pos >= total:
                kind, val = await self._query(token, uri, total)
                if kind == "done":
                    return val
                pos = val
                if pos >= total:
                    raise UploadError("YouTube did not confirm the finished upload.", retriable=True)
            n = min(self.chunk, total - pos)
            data = await self.storage.read_range(key, pos, n)
            try:
                r = await self.http.put(uri, content=data, headers={**self._auth(token),
                                        "Content-Range": f"bytes {pos}-{pos + n - 1}/{total}"})
            except httpx.TransportError:
                r = None
            if r is not None and r.status_code in (200, 201):
                if on_progress:
                    await on_progress(total, total)
                return r.json()
            if r is not None and r.status_code == 308:
                pos, failures = _next_pos(r), 0
                if on_progress:
                    await on_progress(pos, total)
                continue
            if r is not None and not (r.status_code >= 500 or r.status_code == 429):
                _raise_for(r)
            failures += 1
            if failures > self.max_retries:
                raise UploadError("Upload kept failing (network or YouTube errors). Use Retry to resume.", retriable=True)
            await self.sleep(min(2 ** failures, 30))
            try:
                kind, val = await self._query(token, uri, total)
            except (httpx.TransportError, UploadError) as exc:
                if isinstance(exc, UploadError) and not exc.retriable:
                    raise
                continue
            if kind == "done":
                return val
            pos = val
