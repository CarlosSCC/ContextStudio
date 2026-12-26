import asyncio
from pathlib import Path
from typing import Any

import aiosqlite
import boto3
import httpx
from botocore.client import Config as BotoConfig
from fastapi import FastAPI, status
from fastapi.responses import JSONResponse

from contextstudio.config import Settings, get_settings


def _check_minio_sync(settings: Settings) -> str:
    client = boto3.client(
        "s3",
        endpoint_url=settings.storage.endpoint_url,
        aws_access_key_id=settings.storage.access_key,
        aws_secret_access_key=settings.storage.secret_key,
        config=BotoConfig(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1}),
    )
    buckets = [b["Name"] for b in client.list_buckets().get("Buckets", [])]
    if settings.storage.bucket_name not in buckets:
        client.create_bucket(Bucket=settings.storage.bucket_name)
    return "ok"


async def _check_sqlite(settings: Settings) -> str:
    db_path = Path(settings.database.sqlite_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.execute("SELECT 1")
    return "ok"


async def _check_chroma(settings: Settings) -> str:
    url = f"http://{settings.vector_store.host}:{settings.vector_store.port}/api/v2/heartbeat"
    async with httpx.AsyncClient(timeout=2.0) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    return "ok"


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    app = FastAPI(title="ContextStudio", version="0.1.0")

    @app.get("/health", tags=["system"])
    async def health_check() -> JSONResponse:
        services: dict[str, Any] = {}
        overall_healthy = True

        try:
            services["sqlite"] = await _check_sqlite(cfg)
        except Exception as exc:
            services["sqlite"] = f"error: {exc}"
            overall_healthy = False

        try:
            services["minio"] = await asyncio.to_thread(_check_minio_sync, cfg)
        except Exception as exc:
            services["minio"] = f"error: {exc}"
            overall_healthy = False

        try:
            services["vector_store"] = await _check_chroma(cfg)
        except Exception as exc:
            services["vector_store"] = f"error: {exc}"
            overall_healthy = False

        code = status.HTTP_200_OK if overall_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=code,
            content={"status": "healthy" if overall_healthy else "degraded", "services": services},
        )

    return app


app = create_app()
