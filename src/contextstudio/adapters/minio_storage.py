import asyncio
import io
from collections.abc import AsyncIterator
from typing import Any

import boto3
from botocore.client import Config as BotoConfig
from botocore.exceptions import ClientError

from contextstudio.config import StorageConfig
from contextstudio.domain.exceptions import ResourceNotFoundError


class MinioBoto3Adapter:
    """S3-compatible object storage adapter backed by boto3 (MinIO, RustFS, SeaweedFS, AWS S3)."""

    def __init__(self, config: StorageConfig) -> None:
        self._bucket = config.bucket_name
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=config.endpoint_url,
            aws_access_key_id=config.access_key,
            aws_secret_access_key=config.secret_key,
            config=BotoConfig(
                signature_version="s3v4",
                connect_timeout=5,
                read_timeout=30,
                retries={"max_attempts": 2},
            ),
        )

    def _ensure_bucket_sync(self) -> None:
        buckets = [b["Name"] for b in self._client.list_buckets().get("Buckets", [])]
        if self._bucket not in buckets:
            self._client.create_bucket(Bucket=self._bucket)

    async def ensure_bucket(self) -> None:
        await asyncio.to_thread(self._ensure_bucket_sync)

    def _upload_bytes_sync(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=io.BytesIO(data),
            ContentLength=len(data),
            ContentType=content_type,
        )

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(self._upload_bytes_sync, key, data, content_type)

    def _get_object_body_sync(self, key: str) -> Any:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
            return response["Body"]
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code in {"NoSuchKey", "404"}:
                raise ResourceNotFoundError(f"Object not found in storage: {key}") from exc
            raise

    async def download_stream(self, key: str, chunk_size: int = 65536) -> AsyncIterator[bytes]:
        body = await asyncio.to_thread(self._get_object_body_sync, key)
        try:
            while True:
                chunk: bytes = await asyncio.to_thread(body.read, chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(body.close)

    def _delete_object_sync(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)

    async def delete_object(self, key: str) -> None:
        await asyncio.to_thread(self._delete_object_sync, key)
