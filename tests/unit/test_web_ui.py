from pathlib import Path

from fastapi.testclient import TestClient

from contextstudio.config import AuthConfig, DatabaseConfig, LocalAuthConfig, Settings
from contextstudio.main import create_app
from tests.conftest import FakeBlobStorage, FakeEmbedder, FakeTextExtractor, FakeVectorStore


def _build_web_test_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "web_test.db")),
        auth=AuthConfig(
            provider="local",
            local=LocalAuthConfig(
                bootstrap_admin_username="admin",
                bootstrap_admin_password="strong-admin-password",
                default_tenant_id="acme",
            ),
        ),
    )
    app = create_app(
        settings,
        storage=FakeBlobStorage(),
        vector_store=FakeVectorStore(),
        embedder=FakeEmbedder(),
        extractor=FakeTextExtractor(),
    )
    return TestClient(app)


def test_web_dashboard_login_upload_and_partials(tmp_path: Path) -> None:
    with _build_web_test_client(tmp_path) as client:
        # 1. Unauthenticated visit to / redirects to /login
        unauth = client.get("/", follow_redirects=False)
        assert unauth.status_code == 303
        assert unauth.headers["location"] == "/login"

        # 2. Failed login re-renders login page with 401
        bad_login = client.post(
            "/login",
            data={"username": "admin", "password": "wrong-password"},
            follow_redirects=False,
        )
        assert bad_login.status_code == 401
        assert "Invalid username or password" in bad_login.text

        # 3. Valid login sets cookie and redirects to /
        good_login = client.post(
            "/login",
            data={"username": "admin", "password": "strong-admin-password"},
            follow_redirects=False,
        )
        assert good_login.status_code == 303
        assert good_login.headers["location"] == "/"

        # 4. Dashboard renders cleanly
        home = client.get("/")
        assert home.status_code == 200
        assert "ContextStudio" in home.text
        assert "Ingest Document into Vault" in home.text

        # 5. HTMX partial upload renders upload_result partial
        upload_resp = client.post(
            "/partials/upload",
            headers={"HX-Request": "true"},
            data={"collection_name": "general"},
            files={"file": ("guide.md", b"# HTMX Guide\nHypermedia-driven UI.", "text/markdown")},
        )
        assert upload_resp.status_code == 200
        assert "guide.md" in upload_resp.text
        assert "bg-red-50" not in upload_resp.text

        # 6. HTMX files table & search partials render indexed document
        files_partial = client.get("/partials/files", headers={"HX-Request": "true"})
        assert files_partial.status_code == 200
        assert "guide.md" in files_partial.text

        search_partial = client.post(
            "/partials/search",
            headers={"HX-Request": "true"},
            data={"query": "Hypermedia", "collection_name": "general"},
        )
        assert search_partial.status_code == 200
        assert "Hypermedia-driven UI." in search_partial.text

        # 7. Generate Personal API Key via HTMX partial
        key_partial = client.post(
            "/partials/api-keys",
            headers={"HX-Request": "true"},
            data={"name": "Claude Desktop"},
        )
        assert key_partial.status_code == 200
        assert "cs_live_" in key_partial.text
