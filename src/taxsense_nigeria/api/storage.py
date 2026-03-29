from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from typing import Protocol

import aioboto3

from taxsense_nigeria.config import Settings


class StorageClient(Protocol):
    async def upload_bytes(self, *, key: str, data: bytes, content_type: str) -> None: ...

    async def download_bytes(self, *, key: str) -> bytes: ...

    async def put_json(self, *, key: str, payload: dict) -> None: ...

    async def check_bucket_access(self) -> None: ...

    async def close(self) -> None: ...


class S3StorageClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._session = aioboto3.Session()
        self._backoff_delays: Sequence[float] = (0.5, 1.0, 2.0)

    async def upload_bytes(self, *, key: str, data: bytes, content_type: str) -> None:
        await self._with_retries(self._upload_once, key=key, data=data, content_type=content_type)

    async def download_bytes(self, *, key: str) -> bytes:
        return await self._with_retries(self._download_once, key=key)

    async def put_json(self, *, key: str, payload: dict) -> None:
        serialized = json.dumps(payload).encode("utf-8")
        await self.upload_bytes(key=key, data=serialized, content_type="application/json")

    async def check_bucket_access(self) -> None:
        async with self._session.client(
            "s3",
            endpoint_url=self.settings.s3_endpoint_url or None,
            region_name=self.settings.s3_region,
            aws_access_key_id=self.settings.s3_access_key_id or None,
            aws_secret_access_key=self.settings.s3_secret_access_key or None,
        ) as client:
            await client.head_bucket(Bucket=self.settings.s3_bucket)

    async def _upload_once(self, *, key: str, data: bytes, content_type: str) -> None:
        async with self._session.client(
            "s3",
            endpoint_url=self.settings.s3_endpoint_url or None,
            region_name=self.settings.s3_region,
            aws_access_key_id=self.settings.s3_access_key_id or None,
            aws_secret_access_key=self.settings.s3_secret_access_key or None,
        ) as client:
            await client.put_object(
                Bucket=self.settings.s3_bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )

    async def _download_once(self, *, key: str) -> bytes:
        async with self._session.client(
            "s3",
            endpoint_url=self.settings.s3_endpoint_url or None,
            region_name=self.settings.s3_region,
            aws_access_key_id=self.settings.s3_access_key_id or None,
            aws_secret_access_key=self.settings.s3_secret_access_key or None,
        ) as client:
            response = await client.get_object(Bucket=self.settings.s3_bucket, Key=key)
            async with response["Body"] as stream:
                return await stream.read()

    async def _with_retries(self, operation, **kwargs):
        last_error: Exception | None = None
        for delay in (0.0, *self._backoff_delays):
            if delay:
                await asyncio.sleep(delay)
            try:
                return await operation(**kwargs)
            except Exception as exc:  # pragma: no cover - network dependent
                last_error = exc
        assert last_error is not None
        raise last_error

    async def close(self) -> None:
        return None
