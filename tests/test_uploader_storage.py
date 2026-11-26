import os

import httpx
import pytest

from app.integrations.youtube import AuthExpired, SessionExpired, UploadError, YouTubeUploader
from app.services import intake
from app.services.storage import LocalStorage, S3Storage
from tests.fake_youtube import FakeYouTube

CH = 256 * 1024
DATA = os.urandom(CH * 2 + 1234)  # 3 chunks


async def _setup(tmp_path, fy):
    st = LocalStorage(str(tmp_path / "store"))
    src = tmp_path / "v.bin"; src.write_bytes(DATA)
    await st.save_file("videos/v.bin", str(src))
    http = httpx.AsyncClient(transport=fy.transport())
    async def nosleep(_): pass
    return st, http, YouTubeUploader(http, st, chunk_size=CH, sleep=nosleep, max_retries=3)


async def test_full_upload_bytes_identical_and_progress(tmp_path):
    fy = FakeYouTube(); st, http, up = await _setup(tmp_path, fy)
    uri = await up.start_session("tok", {"snippet": {}}, len(DATA), "video/mp4")
    seen = []
    async def prog(p, t): seen.append(p)
    res = await up.upload("tok", "videos/v.bin", uri, len(DATA), start=0, on_progress=prog)
    assert res["id"] == "VID123" and bytes(fy.received) == DATA
    assert seen == sorted(seen) and seen[-1] == len(DATA)


async def test_recovers_from_503_and_dropped_connection(tmp_path):
    fy = FakeYouTube(); fy.fail_next = ["503", "drop"]
    st, http, up = await _setup(tmp_path, fy)
    uri = await up.start_session("tok", {}, len(DATA), "video/mp4")
    res = await up.upload("tok", "videos/v.bin", uri, len(DATA), start=0)
    assert res["id"] == "VID123" and bytes(fy.received) == DATA  # no duplicated/missing bytes


async def test_partial_chunk_accept_continues_from_server_offset(tmp_path):
    fy = FakeYouTube(); fy.partial_once = 1000
    st, http, up = await _setup(tmp_path, fy)
    uri = await up.start_session("tok", {}, len(DATA), "video/mp4")
    await up.upload("tok", "videos/v.bin", uri, len(DATA), start=0)
    assert bytes(fy.received) == DATA


async def test_resume_with_start_none_asks_server(tmp_path):
    fy = FakeYouTube(); st, http, up = await _setup(tmp_path, fy)
    uri = await up.start_session("tok", {}, len(DATA), "video/mp4")
    fy.received += DATA[:CH]  # a previous process already delivered one chunk
    res = await up.upload("tok", "videos/v.bin", uri, len(DATA), start=None)
    assert res["id"] == "VID123" and bytes(fy.received) == DATA


async def test_error_mapping(tmp_path):
    fy = FakeYouTube(); st, http, up = await _setup(tmp_path, fy)
    with pytest.raises(AuthExpired):
        await up.start_session("expired", {}, 10, "video/mp4")
    uri = await up.start_session("tok", {}, len(DATA), "video/mp4")
    fy.fail_next = ["quota"]
    with pytest.raises(UploadError, match="quota") as ei:
        await up.upload("tok", "videos/v.bin", uri, len(DATA), start=0)
    assert not ei.value.retriable
    fy.fail_next = ["404"]
    with pytest.raises(SessionExpired):
        await up.upload("tok", "videos/v.bin", uri, len(DATA), start=0)
    fy.fail_next = ["503"] * 10
    with pytest.raises(UploadError) as ei:
        await up.upload("tok", "videos/v.bin", uri, len(DATA), start=0)
    assert ei.value.retriable


async def test_local_storage_range_and_path_traversal(tmp_path):
    st = LocalStorage(str(tmp_path / "s"))
    f = tmp_path / "a"; f.write_bytes(b"0123456789")
    await st.save_file("videos/a", str(f))
    assert await st.read_range("videos/a", 2, 4) == b"2345" and await st.size("videos/a") == 10
    await st.delete("videos/a"); assert not await st.exists("videos/a")
    with pytest.raises(Exception):
        await st.size("../../etc/passwd")


async def test_s3_storage_with_fake_client(tmp_path):
    class Body:
        def __init__(s, b): s.b = b
        def read(s): return s.b
    class C:
        blobs = {}
        def upload_file(s, path, bucket, key): s.blobs[key] = open(path, "rb").read()
        def head_object(s, Bucket, Key):
            if Key not in s.blobs: raise KeyError
            return {"ContentLength": len(s.blobs[Key])}
        def get_object(s, Bucket, Key, Range):
            a, b = Range.removeprefix("bytes=").split("-"); return {"Body": Body(s.blobs[Key][int(a): int(b) + 1])}
        def delete_object(s, Bucket, Key): s.blobs.pop(Key, None)
    st = S3Storage(C(), "b")
    f = tmp_path / "a"; f.write_bytes(b"0123456789")
    await st.save_file("k", str(f))
    assert await st.exists("k") and await st.size("k") == 10 and await st.read_range("k", 3, 3) == b"345"
    assert not os.path.exists(f)
    await st.delete("k"); assert not await st.exists("k")


async def test_intake_url_rules(tmp_path, monkeypatch):
    st = LocalStorage(str(tmp_path / "s"))
    with pytest.raises(intake.IntakeError, match="https"):
        await intake.download_url("http://example.com/v.mp4", st)
    with pytest.raises(intake.IntakeError, match="Google Drive"):
        await intake.download_url("https://drive.google.com/file/d/x/view", st)
    assert "dl=1" in intake.normalise_url("https://www.dropbox.com/s/abc/v.mp4?dl=0")
    async def private(host): return host != "private.test"
    monkeypatch.setattr(intake, "_resolves_public", private)
    with pytest.raises(intake.IntakeError, match="public"):
        await intake.download_url("https://private.test/v.mp4", st)

    def handler(req):
        if req.url.path == "/redir":
            return httpx.Response(302, headers={"location": "https://private.test/v.mp4"})
        if req.url.path == "/page":
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")
        if req.url.path == "/big":
            return httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"x" * 5000)
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"VIDEOBYTES")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(intake.IntakeError, match="public"):   # redirect to private host is blocked
            await intake.download_url("https://ok.test/redir", st, http)
        with pytest.raises(intake.IntakeError, match="not a video"):
            await intake.download_url("https://ok.test/page", st, http)
        with pytest.raises(intake.IntakeError, match="larger"):
            await intake.download_url("https://ok.test/big", st, http, max_bytes=1000)
        info = await intake.download_url("https://ok.test/clip.mp4", st, http)
    assert info["size"] == 10 and info["filename"] == "clip.mp4" and info["mime"] == "video/mp4"
    assert await st.read_range(info["key"], 0, 10) == b"VIDEOBYTES"
