"""Video storage. Telegram is never the only copy: S3-compatible when configured, local disk otherwise.
NOTE: local disk on free PaaS tiers (e.g. Render) is ephemeral; configure S3 for anything you can't re-send."""
import asyncio
import os
import shutil
import uuid
from pathlib import Path

from app.config import get_settings


class StorageError(Exception):
    pass


def new_key(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()[:8]
    return f"videos/{uuid.uuid4().hex}{ext if ext.isascii() else ''}"


class LocalStorage:
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _p(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not str(p).startswith(str(self.root)):
            raise StorageError("invalid key")
        return p

    async def save_file(self, key: str, src_path: str) -> None:
        def _do():
            dst = self._p(key)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(src_path, dst)
        await asyncio.to_thread(_do)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(lambda: self._p(key).is_file())

    async def size(self, key: str) -> int:
        return await asyncio.to_thread(lambda: self._p(key).stat().st_size)

    async def read_range(self, key: str, start: int, length: int) -> bytes:
        def _do():
            with open(self._p(key), "rb") as f:
                f.seek(start)
                return f.read(length)
        return await asyncio.to_thread(_do)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(lambda: self._p(key).unlink(missing_ok=True))


class S3Storage:
    def __init__(self, client, bucket: str):
        self.c, self.bucket = client, bucket

    async def save_file(self, key: str, src_path: str) -> None:
        await asyncio.to_thread(self.c.upload_file, src_path, self.bucket, key)  # multipart handled by boto3
        os.remove(src_path)

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self.c.head_object, Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    async def size(self, key: str) -> int:
        r = await asyncio.to_thread(self.c.head_object, Bucket=self.bucket, Key=key)
        return int(r["ContentLength"])

    async def read_range(self, key: str, start: int, length: int) -> bytes:
        def _do():
            r = self.c.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{start + length - 1}")
            return r["Body"].read()
        return await asyncio.to_thread(_do)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.c.delete_object, Bucket=self.bucket, Key=key)


def get_storage():
    s = get_settings()
    if s.s3_bucket and s.s3_access_key and s.s3_secret_key:
        import boto3
        client = boto3.client("s3", endpoint_url=s.s3_endpoint_url or None, aws_access_key_id=s.s3_access_key,
                              aws_secret_access_key=s.s3_secret_key, region_name=s.s3_region)
        return S3Storage(client, s.s3_bucket)
    return LocalStorage(s.storage_dir)
