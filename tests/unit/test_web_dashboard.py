from datetime import UTC, datetime

from fastapi.testclient import TestClient

from contextstudio.domain.models import AuthenticatedUser, FileRecord
from tests.conftest import FakeMetadataRepo

HX = {"HX-Request": "true"}


def _login(client: TestClient, username: str, password: str) -> None:
    resp = client.post("/login", data={"username": username, "password": password})
    assert resp.status_code == 200


def _file_record(
    *, file_id: str, tenant_id: str, status: str, filename: str = "doc.txt"
) -> FileRecord:
    return FileRecord(
        file_id=file_id,
        tenant_id=tenant_id,
        uploaded_by="alice",
        filename=filename,
        content_type="text/plain",
        file_size_bytes=42,
        sha256_hash=f"hash-{file_id}",
        minio_key=f"{tenant_id}/{file_id}/{filename}",
        collection_name="general",
        status=status,  # type: ignore[arg-type]
        chunk_count=3 if status == "indexed" else 0,
        embedding_model="fake-mini",
        created_at=datetime.now(UTC),
    )


def test_files_table_empty_state(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.get("/partials/files", headers=HX)
    assert resp.status_code == 200
    assert "No documents yet" in resp.text


def test_upload_returns_banner_and_refresh_trigger(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.post(
        "/partials/upload",
        headers=HX,
        data={"collection_name": "general"},
        files={"file": ("notes.txt", b"hello world content", "text/plain")},
    )
    assert resp.status_code == 200
    assert "indexing in background" in resp.text
    assert resp.headers.get("HX-Trigger") == "refreshFiles"

    # Background ingestion runs on the fakes; file now listed.
    listing = web_client.get("/partials/files", headers=HX)
    assert "notes.txt" in listing.text


def test_upload_rejects_unsupported_type(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.post(
        "/partials/upload",
        headers=HX,
        data={"collection_name": "general"},
        files={"file": ("bad.exe", b"MZ...", "application/octet-stream")},
    )
    assert resp.status_code == 200
    assert "Unsupported file type" in resp.text


def test_processing_row_polls_indexed_row_does_not(
    web_client: TestClient,
    fake_repo: FakeMetadataRepo,
    tenant_a_user: AuthenticatedUser,
) -> None:
    _login(web_client, "alice", "alice-pw")
    proc = _file_record(file_id="f-proc", tenant_id=tenant_a_user.tenant_id, status="processing")
    done = _file_record(file_id="f-done", tenant_id=tenant_a_user.tenant_id, status="indexed")
    fake_repo.records[proc.file_id] = proc
    fake_repo.records[done.file_id] = done

    proc_row = web_client.get("/web/files/f-proc/row", headers=HX)
    assert proc_row.status_code == 200
    assert 'hx-trigger="every 2s"' in proc_row.text
    assert "processing" in proc_row.text

    done_row = web_client.get("/web/files/f-done/row", headers=HX)
    assert done_row.status_code == 200
    assert "every 2s" not in done_row.text
    assert "indexed" in done_row.text


def test_file_row_not_found_returns_empty(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.get("/web/files/does-not-exist/row", headers=HX)
    assert resp.status_code == 200
    assert resp.text == ""


def test_search_missing_collection_shows_message(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.post(
        "/partials/search",
        headers=HX,
        data={"query": "anything", "collection_name": "ghost", "n_results": "5"},
    )
    assert resp.status_code == 200
    assert "not found" in resp.text


def test_search_returns_matches_after_upload(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    web_client.post(
        "/partials/upload",
        headers=HX,
        data={"collection_name": "general"},
        files={"file": ("doc.txt", b"retrieval augmented generation notes", "text/plain")},
    )
    resp = web_client.post(
        "/partials/search",
        headers=HX,
        data={"query": "retrieval", "collection_name": "general", "n_results": "5"},
    )
    assert resp.status_code == 200
    assert "retrieval augmented generation" in resp.text


def test_cross_tenant_file_isolation(
    web_client: TestClient,
    fake_repo: FakeMetadataRepo,
    tenant_a_user: AuthenticatedUser,
) -> None:
    # A file owned by tenant A (alice).
    secret = _file_record(
        file_id="a-secret",
        tenant_id=tenant_a_user.tenant_id,
        status="indexed",
        filename="alice-secret.txt",
    )
    fake_repo.records[secret.file_id] = secret

    # Bob (tenant-beta) logs in and must not see it.
    _login(web_client, "bob", "bob-pw")

    listing = web_client.get("/partials/files", headers=HX)
    assert "alice-secret.txt" not in listing.text

    row = web_client.get("/web/files/a-secret/row", headers=HX)
    assert row.text == ""

    deleted = web_client.delete("/api/files/a-secret", headers=HX)
    assert deleted.status_code == 404
