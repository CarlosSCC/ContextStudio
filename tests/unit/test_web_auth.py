from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import build_web_test_app

HX = {"HX-Request": "true"}


def test_unauthenticated_requests_redirect_to_login(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        page = client.get("/", follow_redirects=False)
        assert page.status_code == 303
        assert page.headers["location"] == "/login"

        hx = client.get("/web/files", headers=HX)
        assert hx.status_code == 200
        assert hx.headers["hx-redirect"] == "/login"


def test_login_failure_and_success_flow(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        page = client.get("/login")
        assert page.status_code == 200
        assert 'hx-post="/login"' in page.text

        bad = client.post(
            "/login",
            data={"username": "admin", "password": "wrong-password"},
            headers=HX,
        )
        assert bad.status_code == 200
        assert "Invalid username or password." in bad.text
        assert "cs_session" not in client.cookies

        ok = client.post(
            "/login",
            data={"username": "admin", "password": "strong-admin-password"},
            headers=HX,
        )
        assert ok.status_code == 200
        assert ok.headers["hx-redirect"] == "/"
        set_cookie = ok.headers["set-cookie"].lower()
        assert "httponly" in set_cookie
        assert "samesite=lax" in set_cookie

        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert "admin" in dashboard.text

        out = client.post("/logout", headers=HX)
        assert out.status_code == 200
        assert out.headers["hx-redirect"] == "/login"
        assert client.get("/", follow_redirects=False).status_code == 303


def test_plain_form_login_redirects(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/login",
            data={"username": "admin", "password": "strong-admin-password"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"


def test_cookie_mutation_without_csrf_header_is_blocked(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        client.post(
            "/login",
            data={"username": "admin", "password": "strong-admin-password"},
            headers=HX,
        )
        resp = client.post("/web/ingest/text", data={"text": "csrf probe snippet"})
        assert resp.status_code == 403


def test_disabled_auth_renders_dashboard_without_login(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "Upload document" in resp.text
        assert client.get("/login").status_code == 404
        assert client.post("/logout").status_code == 404
