import asyncio
import re
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.config import AppConfig, AuthConfig, DatabaseConfig, LocalAuthConfig, Settings
from contextstudio.domain.models import FileRecord, FileStatus
from contextstudio.main import create_app
from tests.conftest import FakeBlobStorage, FakeEmbedder, FakeTextExtractor, FakeVectorStore

ADMIN_PASSWORD = "strong-admin-password"
HX = {"HX-Request": "true"}


def _local_settings(tmp_path: Path) -> Settings:
    return Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "web.db")),
        auth=AuthConfig(
            provider="local",
            local=LocalAuthConfig(
                bootstrap_admin_username="admin",
                bootstrap_admin_password=ADMIN_PASSWORD,
                default_tenant_id="acme",
            ),
        ),
        app=AppConfig(max_upload_mb=1),
    )


def _make_client(settings: Settings) -> TestClient:
    app = create_app(
        settings,
        storage=FakeBlobStorage(),
        vector_store=FakeVectorStore(),
        embedder=FakeEmbedder(),
        extractor=FakeTextExtractor(),
    )
    return TestClient(app)


def _login(client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD) -> None:
    resp = client.post(
        "/login", data={"username": username, "password": password}, follow_redirects=False
    )
    assert resp.status_code == 303
    assert "cs_session" in resp.cookies


def _file_record(
    file_id: str,
    *,
    tenant_id: str = "acme",
    filename: str | None = None,
    status: FileStatus = "indexed",
    sha256_hash: str | None = None,
    collection_name: str = "general",
    chunk_count: int = 3,
    error_message: str | None = None,
) -> FileRecord:
    return FileRecord(
        file_id=file_id,
        tenant_id=tenant_id,
        uploaded_by="admin",
        filename=filename or f"{file_id}.txt",
        content_type="text/plain",
        file_size_bytes=64,
        sha256_hash=sha256_hash or f"sha-{file_id}",
        minio_key=f"{tenant_id}/{file_id}/doc.txt",
        collection_name=collection_name,
        status=status,
        chunk_count=chunk_count,
        embedding_model="fake-mini",
        created_at=datetime.now(UTC),
        error_message=error_message,
    )


def _seed_records(sqlite_path: str, records: list[FileRecord]) -> None:
    async def _run() -> None:
        repo = SqliteAsyncAdapter(sqlite_path)
        await repo.initialize()
        for record in records:
            await repo.upsert_file(record)

    asyncio.run(_run())


def _flip_status(
    sqlite_path: str, tenant_id: str, file_id: str, status: FileStatus, chunk_count: int = 0
) -> None:
    async def _run() -> None:
        repo = SqliteAsyncAdapter(sqlite_path)
        await repo.update_file_status(tenant_id, file_id, status, chunk_count)

    asyncio.run(_run())


def test_unauth_get_root_redirects_to_login(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        resp = client.get("/", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"


def test_login_flow_bad_creds_good_creds_and_logout(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        bad = client.post(
            "/login",
            data={"username": "admin", "password": "wrong-password"},
            follow_redirects=False,
        )
        assert bad.status_code == 401
        assert "Invalid username or password." in bad.text
        assert "cs_session" not in bad.cookies

        good = client.post(
            "/login",
            data={"username": "admin", "password": ADMIN_PASSWORD},
            follow_redirects=False,
        )
        assert good.status_code == 303
        assert good.headers["location"] == "/"
        assert "cs_session" in good.cookies

        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert "Dashboard" in dashboard.text

        logout = client.post("/logout", follow_redirects=False)
        assert logout.status_code == 303
        assert logout.headers["location"] == "/login"

        after = client.get("/", follow_redirects=False)
        assert after.status_code == 303
        assert after.headers["location"] == "/login"


def test_disabled_provider_renders_dashboard_directly(tmp_path: Path) -> None:
    settings = Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "web.db")),
        auth=AuthConfig(
            provider="disabled",
            local=LocalAuthConfig(default_tenant_id="acme"),
        ),
    )
    with _make_client(settings) as client:
        resp = client.get("/", follow_redirects=False)
        assert resp.status_code == 200
        assert "Dashboard" in resp.text

        login = client.get("/login", follow_redirects=False)
        assert login.status_code == 303
        assert login.headers["location"] == "/"


def test_login_page_redirects_when_already_authenticated(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        resp = client.get("/login", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"


def test_processing_row_polls_and_indexed_row_does_not(tmp_path: Path) -> None:
    settings = _local_settings(tmp_path)
    with _make_client(settings) as client:
        _login(client)
        _seed_records(
            settings.database.sqlite_path,
            [
                _file_record("proc-1", filename="processing.txt", status="processing"),
                _file_record("idx-1", filename="indexed.txt"),
            ],
        )

        page = client.get("/")
        assert page.status_code == 200
        assert 'id="file-row-proc-1"' in page.text
        assert 'hx-get="/web/files/proc-1/row"' in page.text
        assert 'hx-trigger="every 2s"' in page.text
        assert 'hx-swap="outerHTML"' in page.text
        assert "Processing&hellip;" in page.text
        # indexed row renders without any polling attributes
        assert 'id="file-row-idx-1"' in page.text
        assert 'hx-get="/web/files/idx-1/row"' not in page.text
        assert "Indexed" in page.text
        assert page.text.count('hx-trigger="every 2s"') == 1

        # flip status -> row stops polling
        _flip_status(settings.database.sqlite_path, "acme", "proc-1", "indexed", chunk_count=5)
        row = client.get("/web/files/proc-1/row")
        assert row.status_code == 200
        assert 'hx-trigger="every 2s"' not in row.text
        assert "Indexed" in row.text


def test_hx_upload_indexes_file_and_triggers_refresh(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        resp = client.post(
            "/web/upload",
            headers=HX,
            files={"file": ("notes.txt", b"ContextStudio upload test", "text/plain")},
            data={"collection_name": "general"},
        )
        assert resp.status_code == 202
        assert "notes.txt" in resp.text
        assert "refreshFiles" in resp.headers["hx-trigger"]
        assert "refreshCollections" in resp.headers["hx-trigger"]

        listed = client.get("/api/files")
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["total"] == 1
        assert payload["items"][0]["filename"] == "notes.txt"
        assert payload["items"][0]["status"] == "indexed"


def test_duplicate_upload_returns_duplicate_banner(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        files = {"file": ("notes.txt", b"same content", "text/plain")}
        first = client.post(
            "/web/upload", headers=HX, files=files, data={"collection_name": "general"}
        )
        assert first.status_code == 202

        second = client.post(
            "/web/upload", headers=HX, files=files, data={"collection_name": "general"}
        )
        assert second.status_code == 200
        assert "already indexed or processing" in second.text


def test_web_delete_file_removes_row_and_data(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        client.post(
            "/web/upload",
            headers=HX,
            files={"file": ("notes.txt", b"delete me", "text/plain")},
            data={"collection_name": "general"},
        )
        file_id = client.get("/api/files").json()["items"][0]["file_id"]

        resp = client.delete(f"/web/files/{file_id}", headers=HX)
        assert resp.status_code == 200
        assert resp.content == b""

        listed = client.get("/api/files").json()
        assert listed["total"] == 0


def test_admin_creates_user_and_member_is_forbidden(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        resp = client.post(
            "/web/settings/users",
            headers=HX,
            data={"username": "alice", "password": "alice-password-123", "role": "member"},
        )
        assert resp.status_code == 200
        assert "User &#39;alice&#39; created." in resp.text

        client.cookies.clear()
        _login(client, "alice", "alice-password-123")

        forbidden = client.post(
            "/web/settings/users",
            headers=HX,
            data={"username": "bob", "password": "bob-password-123", "role": "member"},
        )
        assert forbidden.status_code == 403


def test_api_key_raw_shown_once_then_prefix_only(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        resp = client.post("/web/settings/api-keys", headers=HX, data={"name": "MCP Agent"})
        assert resp.status_code == 200
        match = re.search(r"cs_live_[A-Za-z0-9_-]{20,}", resp.text)
        assert match is not None
        raw_key = match.group(0)

        again = client.get("/web/settings")
        assert again.status_code == 200
        assert raw_key not in again.text
        assert "cs_live_" in again.text


def test_tenant_isolation_file_row_and_delete_return_404(tmp_path: Path) -> None:
    settings = _local_settings(tmp_path)
    with _make_client(settings) as client:
        _login(client)
        _seed_records(
            settings.database.sqlite_path,
            [_file_record("x-1", tenant_id="other-tenant")],
        )

        row = client.get("/web/files/x-1/row")
        assert row.status_code == 404

        dele = client.delete("/web/files/x-1", headers=HX)
        assert dele.status_code == 404


def test_csrf_upload_without_hx_request_is_rejected(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        resp = client.post(
            "/web/upload",
            files={"file": ("notes.txt", b"csrf attempt", "text/plain")},
            data={"collection_name": "general"},
        )
        assert resp.status_code == 403


def test_web_files_dual_mode_full_page_vs_partial(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        full = client.get("/web/files")
        assert full.status_code == 200
        assert full.template.name == "index.html"
        assert "<html" in full.text

        partial = client.get("/web/files", headers=HX)
        assert partial.status_code == 200
        assert partial.template.name == "partials/files_table.html"
        assert "<html" not in partial.text
        assert 'id="files-table"' in partial.text


def test_upload_oversize_and_unsupported_extension_banners(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        big = client.post(
            "/web/upload",
            headers=HX,
            files={"file": ("big.txt", b"x" * (1024 * 1024 + 1), "text/plain")},
            data={"collection_name": "general"},
        )
        assert big.status_code == 413
        assert "maximum allowed size" in big.text

        exe = client.post(
            "/web/upload",
            headers=HX,
            files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
            data={"collection_name": "general"},
        )
        assert exe.status_code == 415
        assert "Unsupported file type" in exe.text


def test_search_renders_results_and_unknown_collection_message(tmp_path: Path) -> None:
    with _make_client(_local_settings(tmp_path)) as client:
        _login(client)
        client.post(
            "/web/upload",
            headers=HX,
            files={"file": ("notes.txt", b"ContextStudio searchable content", "text/plain")},
            data={"collection_name": "general"},
        )

        search = client.post(
            "/web/search",
            headers=HX,
            data={"query": "searchable", "collection_name": "general", "n_results": "5"},
        )
        assert search.status_code == 200
        assert "notes.txt" in search.text
        assert "score 0.95" in search.text

        unknown = client.post(
            "/web/search",
            headers=HX,
            data={"query": "searchable", "collection_name": "nope", "n_results": "5"},
        )
        assert unknown.status_code == 200
        assert "does not exist yet" in unknown.text
