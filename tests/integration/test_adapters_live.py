from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from contextstudio.adapters.chroma_store import ChromaHttpAdapter
from contextstudio.adapters.minio_storage import MinioBoto3Adapter
from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.config import StorageConfig, VectorStoreConfig
from contextstudio.domain.models import FileRecord, TextChunk

pytestmark = pytest.mark.integration


async def test_live_adapters_roundtrip(tmp_path: Path) -> None:
    storage = MinioBoto3Adapter(
        StorageConfig(
            endpoint_url="http://localhost:9000",
            access_key="minioadmin",
            secret_key="",
            bucket_name="contextstudio-vault",
        )
    )
    vectors = ChromaHttpAdapter(VectorStoreConfig(host="localhost", port=8000))
    repo = SqliteAsyncAdapter(str(tmp_path / "int.db"))

    await storage.ensure_bucket()
    await repo.initialize()

    tenant_id = f"int-test-{uuid4().hex[:8]}"
    file_id = str(uuid4())
    key = f"{tenant_id}/{file_id}/hello.txt"

    await storage.upload_bytes(key, b"integration test payload", "text/plain")
    downloaded = b"".join([chunk async for chunk in storage.download_stream(key)])
    assert downloaded == b"integration test payload"

    rec = FileRecord(
        file_id=file_id,
        tenant_id=tenant_id,
        uploaded_by="admin",
        filename="hello.txt",
        content_type="text/plain",
        file_size_bytes=len(downloaded),
        sha256_hash="abc123hash",
        minio_key=key,
        collection_name="general",
        status="indexed",
        chunk_count=1,
        embedding_model="test-model",
        created_at=datetime.now(UTC),
    )
    await repo.upsert_file(rec)
    assert await repo.get_file_by_id(tenant_id, file_id) is not None

    chunk = TextChunk(
        chunk_id=f"{file_id}_chunk_0",
        text="integration test payload",
        metadata={"file_id": file_id, "source_filename": "hello.txt"},
    )
    await vectors.upsert_chunks(
        tenant_id=tenant_id,
        collection_name="general",
        chunks=[chunk],
        embeddings=[[0.25, 0.5, 0.75, 0.1]],
        embedding_model="test-model",
        embedding_dimensions=4,
    )
    matches = await vectors.query(
        tenant_id=tenant_id,
        collection_name="general",
        query_embedding=[0.25, 0.5, 0.75, 0.1],
        n_results=1,
        embedding_model="test-model",
        embedding_dimensions=4,
    )
    assert len(matches) == 1
    assert matches[0].file_id == file_id

    # Cleanup
    await vectors.delete_by_file_id(tenant_id, "general", file_id)
    await storage.delete_object(key)
    assert await repo.delete_file(tenant_id, file_id) is True
