import asyncio
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.domain.models import FileRecord, TextChunk
from tests.conftest import FakeVectorStore, build_web_test_app

HX = {"HX-Request": "true"}


def _upload(
    client: TestClient,
    name: str = "notes.txt",
    content: bytes = b"Hexagonal architecture keeps adapters swappable.",
    collection: str = "general",
) -> httpx.Response:
    return client.post(
        "/web/upload",
        headers=HX,
        files={"file": (name, content, "text/plain")},
        data={"collection_name": collection},
    )


def _seed_beta_file(repo: SqliteAsyncAdapter, vectors: FakeVectorStore) -> str:
    file_id = "beta-file-001"
    record = FileRecord(
        file_id=file_id,
        tenant_id="tenant-beta",
        uploaded_by="bob",
        filename="beta_secret.txt",
        content_type="text/plain",
        file_size_bytes=16,
        sha256_hash="b" * 64,
        minio_key=f"tenant-beta/{file_id}/beta_secret.txt",
        collection_name="general",
        status="indexed",
        chunk_count=1,
        embedding_model="fake-mini",
        created_at=datetime.now(UTC),
    )
    asyncio.run(repo.upsert_file(record))
    chunk = TextChunk(
        chunk_id=f"{file_id}_chunk_0",
        text="Beta tenant confidential strategy.",
        metadata={
            "file_id": file_id,
            "source_filename": "beta_secret.txt",
            "tenant_id": "tenant-beta",
            "minio_key": record.minio_key,
        },
    )
    vectors.collections[("tenant-beta", "general")] = {
        "dimensions": 8,
        "model": "fake-mini",
        "items": {
            chunk.chunk_id: {"chunk": chunk, "embedding": [0.1] * 8, "tenant_id": "tenant-beta"}
        },
    }
    return file_id


def test_upload_polling_and_row_lifecycle(tmp_path: Path) -> None:
    app, repo, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        resp = _upload(client)
        assert resp.status_code == 200
        assert "Uploaded" in resp.text
        assert "notes.txt" in resp.text
        assert 'id="files-panel" hx-swap-oob="true"' in resp.text
        assert 'id="collections-panel" hx-swap-oob="true"' in resp.text
        assert 'hx-trigger="every 2s"' in resp.text

        records, total = asyncio.run(repo.list_files(tenant_id="acme"))
        assert total == 1
        file_id = records[0].file_id

        row = client.get(f"/web/files/{file_id}/row", headers=HX)
        assert row.status_code == 200
        assert "indexed" in row.text
        assert "every 2s" not in row.text
        assert 'id="collections-panel" hx-swap-oob="true"' in row.text

        missing = client.get("/web/files/unknown-id/row", headers=HX)
        assert missing.status_code == 200
        assert missing.text == ""


def test_processing_row_keeps_polling_attributes(tmp_path: Path) -> None:
    app, repo, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        record = FileRecord(
            file_id="proc-001",
            tenant_id="acme",
            uploaded_by="admin",
            filename="pending.txt",
            content_type="text/plain",
            file_size_bytes=8,
            sha256_hash="c" * 64,
            minio_key="acme/proc-001/pending.txt",
            collection_name="general",
            status="processing",
            chunk_count=0,
            embedding_model="fake-mini",
            created_at=datetime.now(UTC),
        )
        asyncio.run(repo.upsert_file(record))

        row = client.get("/web/files/proc-001/row", headers=HX)
        assert row.status_code == 200
        assert 'hx-get="/web/files/proc-001/row"' in row.text
        assert 'hx-trigger="every 2s"' in row.text
        assert 'hx-swap="outerHTML"' in row.text
        assert "animate-pulse" in row.text


def test_upload_validation_and_duplicate(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path, provider="disabled", max_upload_mb=1)
    with TestClient(app) as client:
        bad_type = _upload(client, name="tool.exe", content=b"binary payload")
        assert bad_type.status_code == 200
        assert "bg-red-50" in bad_type.text

        too_big = _upload(client, name="big.txt", content=b"x" * (2 * 1024 * 1024))
        assert too_big.status_code == 200
        assert "bg-red-50" in too_big.text

        first = _upload(client)
        assert "Uploaded" in first.text
        dup = _upload(client)
        assert dup.status_code == 200
        assert "already indexed or processing" in dup.text


def test_delete_removes_row_and_refreshes_collections(tmp_path: Path) -> None:
    app, repo, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        _upload(client)
        records, _ = asyncio.run(repo.list_files(tenant_id="acme"))
        file_id = records[0].file_id

        resp = client.delete(f"/web/files/{file_id}", headers=HX)
        assert resp.status_code == 200
        assert 'id="collections-panel" hx-swap-oob="true"' in resp.text
        assert 'id="files-panel" hx-swap-oob="true"' in resp.text
        assert "0 total" in resp.text
        assert "File deleted." in resp.text
        _, total = asyncio.run(repo.list_files(tenant_id="acme"))
        assert total == 0

        again = client.delete(f"/web/files/{file_id}", headers=HX)
        assert again.status_code == 200
        assert "already deleted" in again.text


def test_files_pagination(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        for i in range(3):
            _upload(client, name=f"doc{i}.txt", content=f"Unique content number {i}".encode())

        page1 = client.get("/web/files?limit=2", headers=HX)
        assert page1.status_code == 200
        assert page1.text.count('<tr id="file-') == 2
        assert "offset=2" in page1.text
        assert "disabled" in page1.text

        page2 = client.get("/web/files?limit=2&offset=2", headers=HX)
        assert page2.text.count('<tr id="file-') == 1


def test_search_partial_and_full_page(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        _upload(client)

        partial = client.get(
            "/web/search",
            params={"query": "hexagonal adapters", "collection_name": "general"},
            headers=HX,
        )
        assert partial.status_code == 200
        assert "Hexagonal architecture" in partial.text
        assert "/api/files/" in partial.text
        assert "tenant_id=" not in partial.text

        full = client.get(
            "/web/search", params={"query": "hexagonal adapters", "collection_name": "general"}
        )
        assert full.status_code == 200
        assert "<!doctype html" in full.text
        assert "Hexagonal architecture" in full.text

        files = client.get("/web/files", headers=HX)
        assert "tenant_id=" not in files.text


def test_text_ingest_and_duplicate(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        data = {"text": "Decision: use MinIO for blobs.", "collection_name": "chat_memory"}
        first = client.post("/web/ingest/text", headers=HX, data=data)
        assert first.status_code == 200
        assert "Snippet saved" in first.text
        assert "chat_memory" in first.text

        dup = client.post("/web/ingest/text", headers=HX, data=data)
        assert dup.status_code == 200
        assert "already indexed or processing" in dup.text

        empty = client.post("/web/ingest/text", headers=HX, data={"text": "   "})
        assert empty.status_code == 200
        assert "bg-red-50" in empty.text


def test_tenant_isolation_across_web_surface(tmp_path: Path) -> None:
    app, repo, vectors = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        client.post(
            "/login",
            data={"username": "admin", "password": "strong-admin-password"},
            headers=HX,
        )
        beta_id = _seed_beta_file(repo, vectors)
        _upload(client)

        files = client.get("/web/files", headers=HX)
        assert "beta_secret.txt" not in files.text

        row = client.get(f"/web/files/{beta_id}/row", headers=HX)
        assert row.status_code == 200
        assert row.text == ""

        client.delete(f"/web/files/{beta_id}", headers=HX)
        assert asyncio.run(repo.get_file_by_id("tenant-beta", beta_id)) is not None

        results = client.get(
            "/web/search",
            params={"query": "confidential strategy", "collection_name": "general"},
            headers=HX,
        )
        assert "Beta tenant confidential" not in results.text

        download = client.get(f"/api/files/{beta_id}/download")
        assert download.status_code == 404
