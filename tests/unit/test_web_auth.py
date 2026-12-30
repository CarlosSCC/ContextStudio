from fastapi.testclient import TestClient

from contextstudio.adapters.auth_disabled import DisabledAuthAdapter
from contextstudio.config import AppConfig, AuthConfig, Settings
from contextstudio.main import create_app

HX = {"HX-Request": "true"}


def _login(client: TestClient, username: str, password: str) -> None:
    resp = client.post("/login", data={"username": username, "password": password})
    assert resp.status_code == 200
    assert resp.headers.get("HX-Redirect") == "/"


def test_root_redirects_to_login_when_unauthenticated(web_client: TestClient) -> None:
    resp = web_client.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_login_page_renders(web_client: TestClient) -> None:
    resp = web_client.get("/login")
    assert resp.status_code == 200
    assert "Sign in" in resp.text


def test_login_success_sets_cookie_and_renders_dashboard(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    assert "cs_session" in web_client.cookies

    dash = web_client.get("/")
    assert dash.status_code == 200
    assert "Documents" in dash.text
    assert "Upload document" in dash.text


def test_login_failure_returns_error_banner(web_client: TestClient) -> None:
    resp = web_client.post("/login", data={"username": "alice", "password": "wrong"})
    assert resp.status_code == 200
    assert "HX-Redirect" not in resp.headers
    assert "Invalid username or password" in resp.text


def test_logout_clears_cookie_and_redirects(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    out = web_client.post("/logout", headers=HX)
    assert out.status_code == 200
    assert out.headers.get("HX-Redirect") == "/login"

    web_client.cookies.clear()
    after = web_client.get("/", follow_redirects=False)
    assert after.status_code == 303
    assert after.headers["location"] == "/login"


def test_disabled_mode_renders_dashboard_without_login(
    fake_storage: object,
    fake_repo: object,
    fake_vectors: object,
    fake_embedder: object,
    fake_extractor: object,
) -> None:
    settings = Settings(
        app=AppConfig(session_secret_key="x", templates_dir="templates"),
        auth=AuthConfig(provider="disabled"),
    )
    app = create_app(
        settings,
        storage=fake_storage,  # type: ignore[arg-type]
        metadata_repo=fake_repo,  # type: ignore[arg-type]
        vector_store=fake_vectors,  # type: ignore[arg-type]
        embedder=fake_embedder,  # type: ignore[arg-type]
        extractor=fake_extractor,  # type: ignore[arg-type]
        auth_port=DisabledAuthAdapter(default_tenant_id="default"),
    )
    with TestClient(app) as client:
        dash = client.get("/")
        assert dash.status_code == 200
        assert "Documents" in dash.text

        login_redirect = client.get("/login", follow_redirects=False)
        assert login_redirect.status_code == 303
        assert login_redirect.headers["location"] == "/"
