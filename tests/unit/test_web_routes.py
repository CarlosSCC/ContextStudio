from __future__ import annotations

import asyncio
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.config import AuthConfig, DatabaseConfig, LocalAuthConfig, Settings
from contextstudio.main import create_app
from tests.conftest import (
    FakeBlobStorage,
    FakeEmbedder,
    FakeTextExtractor,
    FakeVectorStore,
)

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "strong-admin-password"
HX = {"HX-Request": "true"}


def _local_settings(tmp_path: Path) -> Settings:
    return Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "web_test.db")),
        auth=AuthConfig(
            provider="local",
            local=LocalAuthConfig(
                bootstrap_admin_username=ADMIN_USERNAME,
                bootstrap_admin_password=ADMIN_PASSWORD,
                default_tenant_id="acme",
            ),
        ),
    )


def _build_client(tmp_path: Path, settings: Settings | None = None) -> TestClient:
    app: FastAPI = create_app(
        settings or _local_settings(tmp_path),
        storage=FakeBlobStorage(),
        vector_store=FakeVectorStore(),
        embedder=FakeEmbedder(),
        extractor=FakeTextExtractor(),
    )
    return TestClient(app, follow_redirects=False)


def _login(
    client: TestClient,
    username: str = ADMIN_USERNAME,
    password: str = ADMIN_PASSWORD,
) -> None:
    response = client.post(
        "/login",
        data={"username": username, "password": password},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def _upload_text(
    client: TestClient,
    filename: str,
    content: bytes = b"ContextStudio test document body.",
    collection_name: str = "docs",
) -> None:
    response = client.post(
        "/web/upload",
        headers=HX,
        data={"collection_name": collection_name},
        files={"file": (filename, content, "text/plain")},
    )
    assert response.status_code == 200
    assert response.headers.get("HX-Trigger") == "fileUploaded"


def _first_file_id(html: str) -> str:
    match = re.search(r'id="file-row-([^"]+)"', html)
    assert match is not None, "Expected a file row in HTML"
    return match.group(1)


def test_unauthenticated_redirects_and_login_logout_flow(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        # Unauthenticated page load redirects; HTMX requests get HX-Redirect
        page = client.get("/")
        assert page.status_code == 303
        assert page.headers["location"] == "/login"

        hx_page = client.get("/", headers=HX)
        assert hx_page.status_code == 401
        assert hx_page.headers["HX-Redirect"] == "/login"

        login_page = client.get("/login")
        assert login_page.status_code == 200
        assert "Sign in to ContextStudio" in login_page.text

        bad_login = client.post("/login", data={"username": "admin", "password": "wrong-password"})
        assert bad_login.status_code == 401
        assert "Invalid username or password" in bad_login.text
        assert "cs_session" not in bad_login.cookies

        good_login = client.post(
            "/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD}
        )
        assert good_login.status_code == 303
        assert good_login.headers["location"] == "/"
        set_cookie = good_login.headers["set-cookie"]
        assert "cs_session=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()

        # Authenticated users visiting /login are redirected to the dashboard
        assert client.get("/login").status_code == 303

        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert dashboard.headers["cache-control"] == "no-store"
        assert "ContextStudio" in dashboard.text
        assert "cdn.jsdelivr.net/npm/@tailwindcss/browser@4.3.5" in dashboard.text
        assert "cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js" in dashboard.text
        assert 'hx-post="/logout"' in dashboard.text
        assert ADMIN_USERNAME in dashboard.text
        assert "acme" in dashboard.text

        # Logout without CSRF/HX header is rejected for cookie-authenticated clients
        blocked_logout = client.post("/logout")
        assert blocked_logout.status_code == 403

        logout = client.post("/logout", headers=HX)
        assert logout.status_code == 200
        assert logout.headers["HX-Redirect"] == "/login"
        assert client.get("/").status_code == 303


def test_upload_partial_row_polling_and_missing_file_behavior(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        _login(client)
        content = b"Hexagonal architecture notes for ContextStudio."

        upload = client.post(
            "/web/upload",
            headers=HX,
            data={"collection_name": "docs"},
            files={"file": ("notes.txt", content, "text/plain")},
        )
        assert upload.status_code == 200
        assert upload.headers.get("HX-Trigger") == "fileUploaded"
        assert "Uploaded:" in upload.text
        assert "notes.txt" in upload.text
        assert "docs" in upload.text

        files = client.get("/web/files", headers=HX)
        assert files.status_code == 200
        assert "notes.txt" in files.text
        assert "Indexed" in files.text
        assert 'hx-trigger="every 2s"' not in files.text
        assert "/api/files/" in files.text
        assert "/download" in files.text
        file_id = _first_file_id(files.text)

        duplicate = client.post(
            "/web/upload",
            headers=HX,
            data={"collection_name": "docs"},
            files={"file": ("copy.txt", content, "text/plain")},
        )
        assert duplicate.status_code == 200
        assert "Duplicate skipped" in duplicate.text
        assert duplicate.headers.get("HX-Trigger") == "fileUploaded"

        adapter = SqliteAsyncAdapter(str(tmp_path / "web_test.db"))
        asyncio.run(
            adapter.update_file_status(tenant_id="acme", file_id=file_id, status="processing")
        )

        processing_row = client.get(f"/web/files/{file_id}/row", headers=HX)
        assert processing_row.status_code == 200
        assert f'hx-get="/web/files/{file_id}/row"' in processing_row.text
        assert 'hx-trigger="every 2s"' in processing_row.text
        assert 'hx-swap="outerHTML"' in processing_row.text
        assert "Processing..." in processing_row.text

        asyncio.run(
            adapter.update_file_status(
                tenant_id="acme",
                file_id=file_id,
                status="failed",
                error_message="Simulated parse failure",
            )
        )
        failed_row = client.get(f"/web/files/{file_id}/row", headers=HX)
        assert failed_row.status_code == 200
        assert "Failed" in failed_row.text
        assert "Simulated parse failure" in failed_row.text
        assert 'hx-trigger="every 2s"' not in failed_row.text

        # Missing/polled file returns an empty 200 so HTMX removes the stale row
        missing_hx = client.get("/web/files/does-not-exist/row", headers=HX)
        assert missing_hx.status_code == 200
        assert missing_hx.text == ""

        # Non-HTMX requests still render the full dashboard fallback
        missing_full = client.get("/web/files/does-not-exist/row")
        assert missing_full.status_code == 200
        assert 'id="files-table-container"' in missing_full.text


def test_files_collections_filter_pagination_and_full_page_fallbacks(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        _login(client)
        _upload_text(client, "alpha.txt", b"Alpha document content.", "docs")
        _upload_text(client, "beta.txt", b"Beta document content.", "docs")
        _upload_text(client, "gamma.txt", b"Gamma document content.", "chat")

        filtered = client.get("/web/files?collection_name=docs&limit=1", headers=HX)
        assert filtered.status_code == 200
        assert "Showing 1 of 2 files" in filtered.text
        assert "offset=1" in filtered.text
        assert "limit=1" in filtered.text
        assert "collection_name=docs" in filtered.text
        assert "gamma.txt" not in filtered.text

        next_page = client.get("/web/files?collection_name=docs&limit=1&offset=1", headers=HX)
        assert next_page.status_code == 200
        assert "Showing 1 of 2 files" in next_page.text
        assert "offset=0" in next_page.text

        collections_partial = client.get("/web/collections", headers=HX)
        assert collections_partial.status_code == 200
        assert "docs" in collections_partial.text
        assert "chat" in collections_partial.text
        assert "chunks" in collections_partial.text

        # Both partial endpoints serve full dashboard HTML without HX-Request
        full_files = client.get("/web/files?collection_name=docs&limit=1")
        assert full_files.status_code == 200
        assert 'id="files-table-container"' in full_files.text
        assert 'id="collections-container"' in full_files.text

        full_collections = client.get("/web/collections")
        assert full_collections.status_code == 200
        assert 'id="collections-container"' in full_collections.text

        assert client.get("/web/files?limit=0", headers=HX).status_code == 422
        assert client.get("/web/files?offset=-1", headers=HX).status_code == 422


def test_search_partial_success_errors_and_escaping(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        _login(client)

        missing_collection = client.post(
            "/web/search",
            headers=HX,
            data={"query": "architecture", "collection_name": "general", "n_results": "5"},
        )
        assert missing_collection.status_code == 200
        assert "Collection &#39;general&#39; not found." in missing_collection.text

        empty_query = client.post(
            "/web/search",
            headers=HX,
            data={"query": "   ", "collection_name": "general"},
        )
        assert empty_query.status_code == 200
        assert "Search query cannot be empty." in empty_query.text

        _upload_text(
            client,
            "guide.txt",
            b"Hexagonal architecture keeps domain services independent of vendors.",
            "docs",
        )
        results = client.post(
            "/web/search",
            headers=HX,
            data={"query": "architecture", "collection_name": "docs", "n_results": "3"},
        )
        assert results.status_code == 200
        assert "guide.txt" in results.text
        assert "Score: 0.95" in results.text
        assert "Download Source" in results.text
        assert "Hexagonal architecture" in results.text

        escaped = client.post(
            "/web/search",
            headers=HX,
            data={"query": "<script>alert(1)</script>", "collection_name": "docs"},
        )
        assert escaped.status_code == 200
        assert "<script>alert(1)</script>" not in escaped.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in escaped.text

        # Non-HTMX search POST returns full dashboard with search result state
        full_search = client.post(
            "/web/search",
            headers={"X-CSRF-Token": "1"},
            data={"query": "architecture", "collection_name": "docs"},
        )
        assert full_search.status_code == 200
        assert 'id="search-results-container"' in full_search.text
        assert "guide.txt" in full_search.text


def test_delete_flow_requires_csrf_and_triggers_refresh(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        _login(client)
        _upload_text(client, "delete-me.txt", b"Temporary delete target.", "docs")
        files = client.get("/web/files", headers=HX)
        file_id = _first_file_id(files.text)

        # Cookie-authenticated DELETE without HX-Request or X-CSRF-Token -> 403
        no_csrf = client.delete(f"/api/files/{file_id}")
        assert no_csrf.status_code == 403

        # X-CSRF-Token header works but non-HTMX delete has no refresh trigger
        token_delete = client.delete(f"/api/files/{file_id}", headers={"X-CSRF-Token": "1"})
        assert token_delete.status_code == 204
        assert "HX-Trigger" not in token_delete.headers

        after_delete = client.get("/web/files", headers=HX)
        assert "delete-me.txt" not in after_delete.text

        # HTMX delete returns 204 with HX-Trigger so tables and collections refresh
        _upload_text(client, "delete-hx.txt", b"Second temporary target.", "docs")
        file_id = _first_file_id(client.get("/web/files", headers=HX).text)
        hx_delete = client.delete(f"/api/files/{file_id}", headers=HX)
        assert hx_delete.status_code == 204
        assert hx_delete.headers["HX-Trigger"] == "fileDeleted"
        assert "delete-hx.txt" not in client.get("/web/files", headers=HX).text


def test_settings_api_keys_users_and_role_permissions(tmp_path: Path) -> None:
    with _build_client(tmp_path) as client:
        _login(client)

        settings_partial = client.get("/web/settings", headers=HX)
        assert settings_partial.status_code == 200
        assert "Workspace Settings" in settings_partial.text
        assert "Personal API Keys" in settings_partial.text
        assert "Tenant Users" in settings_partial.text
        assert "No Personal API Keys issued yet." in settings_partial.text

        created = client.post(
            "/web/settings/api-keys",
            headers=HX,
            data={"name": "Laptop MCP"},
        )
        assert created.status_code == 200
        assert "it will not be shown again" in created.text
        key_match = re.search(r"(cs_live_[A-Za-z0-9_\-]+)", created.text)
        assert key_match is not None
        raw_key = key_match.group(1)
        assert "Laptop MCP" in created.text

        refreshed = client.get("/web/settings", headers=HX)
        assert refreshed.status_code == 200
        assert raw_key not in refreshed.text
        assert "Laptop MCP" in refreshed.text
        key_id_match = re.search(r'hx-delete="/web/settings/api-keys/([^"]+)"', refreshed.text)
        assert key_id_match is not None
        key_id = key_id_match.group(1)

        revoked = client.delete(f"/web/settings/api-keys/{key_id}", headers=HX)
        assert revoked.status_code == 200
        assert "No Personal API Keys issued yet." in revoked.text

        disabled_management = client.post(
            "/web/settings/api-keys",
            headers=HX,
            data={"name": "Bad Key"},
        )
        assert disabled_management.status_code == 200

        # Admin creates a member user
        created_user = client.post(
            "/web/settings/users",
            headers=HX,
            data={
                "username": "bob",
                "password": "bob-password-123",
                "role": "member",
            },
        )
        assert created_user.status_code == 200
        assert "bob" in created_user.text

        # Full-page fallback opens the settings modal
        full_settings = client.post(
            "/web/settings/api-keys",
            headers={"X-CSRF-Token": "1"},
            data={"name": "Fallback Key"},
        )
        assert full_settings.status_code == 200
        assert re.search(r'id="settings-toggle"[^>]*checked', full_settings.text)
        assert "Fallback Key" in full_settings.text

        # Member login: no admin user form; user creation endpoint returns 403
        client.post("/logout", headers=HX)
        _login(client, "bob", "bob-password-123")

        member_settings = client.get("/web/settings", headers=HX)
        assert member_settings.status_code == 200
        assert "Personal API Keys" in member_settings.text
        assert "Tenant Users" not in member_settings.text

        forbidden = client.post(
            "/web/settings/users",
            headers=HX,
            data={"username": "carol", "password": "carol-password-123", "role": "member"},
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["detail"] == "Administrator privileges required."


def test_disabled_auth_dashboard_hides_logout_and_management_forms(tmp_path: Path) -> None:
    settings = Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "disabled_test.db")),
        auth=AuthConfig(provider="disabled", local=LocalAuthConfig(default_tenant_id="local")),
    )
    with _build_client(tmp_path, settings=settings) as client:
        login_page = client.get("/login")
        assert login_page.status_code == 303
        assert login_page.headers["location"] == "/"

        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert "ContextStudio" in dashboard.text
        assert 'hx-post="/logout"' not in dashboard.text
        assert "local" in dashboard.text

        settings_partial = client.get("/web/settings", headers=HX)
        assert settings_partial.status_code == 200
        assert "requires" in settings_partial.text
        assert "auth.provider: local" in settings_partial.text
        assert "Generate Key" not in settings_partial.text
        assert "Tenant Users" not in settings_partial.text
