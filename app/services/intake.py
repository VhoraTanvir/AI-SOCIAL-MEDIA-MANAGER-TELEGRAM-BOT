"""Getting a video into storage: small files from Telegram (Bot API caps downloads at 20 MB) or any direct https link."""
import asyncio
import ipaddress
import os
import socket
import tempfile
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx

from app.config import get_settings
from app.services.storage import new_key

TELEGRAM_LIMIT = 20 * 1024 * 1024
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mpg", ".mpeg", ".wmv", ".flv", ".3gp")


class IntakeError(Exception):
    pass


async def _resolves_public(host: str) -> bool:
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def normalise_url(url: str) -> str:
    u = urlparse(url.strip())
    if u.scheme != "https" or not u.hostname:
        raise IntakeError("Only https:// links are accepted.")
    host = u.hostname.lower()
    if host in ("drive.google.com", "docs.google.com"):
        raise IntakeError("Google Drive share links can't be downloaded reliably. Use a direct link "
                          "(Dropbox, S3/R2 presigned URL, or your own server).")
    if host.endswith("dropbox.com"):  # share page -> direct download
        q = dict(parse_qsl(u.query)); q["dl"] = "1"
        u = u._replace(query=urlencode(q))
    return urlunparse(u)


async def download_telegram_video(bot, file_id: str, size: int | None, filename: str, storage) -> tuple[str, int]:
    if size and size > TELEGRAM_LIMIT:
        raise IntakeError("Telegram only lets bots download files up to 20 MB. Send a direct download link instead.")
    fd, tmp = tempfile.mkstemp(); os.close(fd)
    try:
        await bot.download(file_id, destination=tmp)
        n = os.path.getsize(tmp)
        key = new_key(filename)
        await storage.save_file(key, tmp)
        return key, n
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


async def download_url(url: str, storage, http: httpx.AsyncClient | None = None, max_bytes: int | None = None) -> dict:
    max_bytes = max_bytes or get_settings().max_video_bytes
    own = http is None
    http = http or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=15))
    fd, tmp = tempfile.mkstemp(); os.close(fd)
    try:
        current = normalise_url(url)
        for _hop in range(6):  # follow redirects manually so every hop is checked
            host = urlparse(current).hostname
            if not await _resolves_public(host):
                raise IntakeError("That address isn't a public internet host, so I won't fetch it.")
            async with http.stream("GET", current, follow_redirects=False) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    current = normalise_url(str(httpx.URL(current).join(r.headers["location"])))
                    continue
                if r.status_code != 200:
                    raise IntakeError(f"The link returned HTTP {r.status_code}.")
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                name = os.path.basename(urlparse(current).path) or "video.mp4"
                if not (ctype.startswith("video/") or ctype == "application/octet-stream" or name.lower().endswith(VIDEO_EXT)):
                    raise IntakeError(f"That link serves '{ctype or 'unknown'}', not a video file.")
                declared = int(r.headers.get("content-length", 0) or 0)
                if declared > max_bytes:
                    raise IntakeError(f"File is larger than the {max_bytes // 1024**2} MB limit.")
                n = 0
                with open(tmp, "wb") as f:
                    async for chunk in r.aiter_bytes(1024 * 1024):
                        n += len(chunk)
                        if n > max_bytes:
                            raise IntakeError(f"File is larger than the {max_bytes // 1024**2} MB limit.")
                        f.write(chunk)
                if n == 0:
                    raise IntakeError("The link returned an empty file.")
                key = new_key(name)
                await storage.save_file(key, tmp)
                import mimetypes
                mime = ctype if ctype.startswith("video/") else (mimetypes.guess_type(name)[0] or "application/octet-stream")
                return {"key": key, "size": n, "filename": name, "mime": mime}
        raise IntakeError("Too many redirects.")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
        if own:
            await http.aclose()
