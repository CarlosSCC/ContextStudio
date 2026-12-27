from pathlib import Path

from fastapi.testclient import TestClient

from contextstudio.config import AuthConfig, DatabaseConfig, LocalAuthConfig, Settings
from contextstudio.main import create_app
from tests.conftest import FakeBlobStorage, FakeEmbedder, FakeTextExtractor, FakeVectorStore


def _build_local_auth_test_app(tmp_path: Path) -> TestClient:
    settings = Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "api_test.db")),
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


def test_local_auth_api_keys_csrf_and_text_ingestion(tmp_path: Path) -> None:
    with _build_local_auth_test_app(tmp_path) as client:
        # 1. Unauthenticated access is blocked
        assert client.get("/api/files").status_code == 401

        # 2. Admin logs in via /api/auth/login -> sets HttpOnly cookie
        login_resp = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "strong-admin-password"},
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["tenant_id"] == "acme"

        # 3. Cookie mutation without HX-Request or X-CSRF-Token is blocked (403)
        no_csrf = client.post(
            "/api/users",
            json={"username": "alice", "password": "alice-password-123", "role": "member"},
        )
        assert no_csrf.status_code == 403

        # 4. Cookie mutation with HX-Request succeeds
        create_user = client.post(
            "/api/users",
            headers={"HX-Request": "true"},
            json={"username": "alice", "password": "alice-password-123", "role": "member"},
        )
        assert create_user.status_code == 201

        # 5. Issue a Personal API Key and use Bearer auth (no CSRF header needed)
        key_resp = client.post(
            "/api/api-keys",
            headers={"HX-Request": "true"},
            json={"name": "MCP Agent Key"},
        )
        assert key_resp.status_code == 201
        raw_key = key_resp.json()["raw_key"]
        assert raw_key.startswith("cs_live_")

        client.cookies.clear()
        auth_headers = {"Authorization": f"Bearer {raw_key}"}

        # 6. Direct text ingestion (chat_memory) + deduplication
        ingest_1 = client.post(
            "/api/ingest/text",
            headers=auth_headers,
            json={
                "collection_name": "chat_memory",
                "text": "User prefers Hexagonal Architecture with SQLite and MinIO.",
                "source_label": "session-001",
            },
        )
        assert ingest_1.status_code == 202
        assert ingest_1.json()["duplicate"] is False

        ingest_dup = client.post(
            "/api/ingest/text",
            headers=auth_headers,
            json={
                "collection_name": "chat_memory",
                "text": "User prefers Hexagonal Architecture with SQLite and MinIO.",
                "source_label": "session-001",
            },
        )
        assert ingest_dup.status_code == 200
        assert ingest_dup.json()["duplicate"] is True

        # 7. Query chat_memory collection
        query_resp = client.post(
            "/api/query",
            headers=auth_headers,
            json={
                "collection_name": "chat_memory",
                "query": "Hexagonal Architecture",
                "n_results": 2,
            },
        )
        assert query_resp.status_code == 200
        assert len(query_resp.json()["matches"]) == 1
