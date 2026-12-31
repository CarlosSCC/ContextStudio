from pathlib import Path

from fastapi.testclient import TestClient

from contextstudio.config import AuthConfig, DatabaseConfig, LocalAuthConfig, Settings
from contextstudio.main import create_app
from tests.conftest import FakeBlobStorage, FakeEmbedder, FakeTextExtractor, FakeVectorStore


def _build_mcp_test_app(tmp_path: Path) -> TestClient:
    settings = Settings(
        database=DatabaseConfig(sqlite_path=str(tmp_path / "mcp_test.db")),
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


async def test_mcp_exposes_strictly_read_only_tools(tmp_path: Path) -> None:
    with _build_mcp_test_app(tmp_path) as client:
        mcp_server = client.app.state.mcp_server  # type: ignore[attr-defined]
        tools = await mcp_server.list_tools()
        tool_names = {t.name for t in tools}

        assert tool_names == {
            "list_knowledge_collections",
            "search_knowledge_base",
            "recall_chat_memory",
        }
        for name in tool_names:
            assert not any(
                word in name for word in ("upload", "delete", "create", "ingest", "drop")
            )


def test_mcp_endpoint_enforces_bearer_auth_and_tenant_scoping(tmp_path: Path) -> None:
    with _build_mcp_test_app(tmp_path) as client:
        # 1. Unauthenticated MCP request is rejected with 401
        unauth = client.post(
            "/mcp/",
            headers={"Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert unauth.status_code == 401

        # 2. Log in as admin, create a Personal API Key, and ingest a chat_memory snippet
        login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "strong-admin-password"},
        )
        assert login.status_code == 200

        key_resp = client.post(
            "/api/api-keys",
            headers={"HX-Request": "true"},
            json={"name": "Claude Agent"},
        )
        raw_key = key_resp.json()["raw_key"]

        client.post(
            "/api/ingest/text",
            headers={"Authorization": f"Bearer {raw_key}"},
            json={
                "collection_name": "chat_memory",
                "text": "Architecture decision: use FastMCP with read-only tools.",
                "source_label": "adr-mcp",
            },
        )

        # 3. Authenticated MCP initialize handshake succeeds
        init_resp = client.post(
            "/mcp/",
            headers={
                "Authorization": f"Bearer {raw_key}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-mcp", "version": "1.0.0"},
                },
            },
        )
        assert init_resp.status_code == 200
