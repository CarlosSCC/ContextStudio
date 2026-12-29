import re
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import build_web_test_app

HX = {"HX-Request": "true"}
ADMIN_PASSWORD = "strong-admin-password"


def _login(client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD) -> None:
    resp = client.post("/login", data={"username": username, "password": password}, headers=HX)
    assert resp.status_code == 200


def test_settings_modal_open_close_and_user_creation(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        _login(client)
        modal = client.get("/web/settings", headers=HX)
        assert modal.status_code == 200
        assert "Create user" in modal.text
        assert 'hx-get="/web/settings/close"' in modal.text

        closed = client.get("/web/settings/close", headers=HX)
        assert closed.status_code == 200
        assert closed.text == ""

        form = {"username": "bob", "password": "bob-password-123", "role": "member"}
        created = client.post("/web/settings/users", headers=HX, data=form)
        assert created.status_code == 200
        assert "bob" in created.text

        dup = client.post("/web/settings/users", headers=HX, data=form)
        assert dup.status_code == 200
        assert "bg-red-50" in dup.text


def test_member_cannot_create_users(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        _login(client)
        client.post(
            "/web/settings/users",
            headers=HX,
            data={"username": "bob", "password": "bob-password-123", "role": "member"},
        )
        client.cookies.clear()
        _login(client, "bob", "bob-password-123")

        modal = client.get("/web/settings", headers=HX)
        assert modal.status_code == 200
        assert "Create user" not in modal.text

        blocked = client.post(
            "/web/settings/users",
            headers=HX,
            data={"username": "eve", "password": "eve-password-123", "role": "member"},
        )
        assert blocked.status_code == 200
        assert blocked.headers.get("hx-redirect") == "/"


def test_api_key_shown_once_and_revocable(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path)
    with TestClient(app) as client:
        _login(client)
        created = client.post("/web/settings/api-keys", headers=HX, data={"name": "Claude MCP"})
        assert created.status_code == 200
        match = re.search(r"cs_live_[A-Za-z0-9_-]+", created.text)
        assert match is not None
        raw_key = match.group(0)
        assert len(raw_key) > 20
        assert "shown only once" in created.text

        modal = client.get("/web/settings", headers=HX)
        assert raw_key not in modal.text
        assert raw_key[:12] in modal.text

        key_match = re.search(r'hx-delete="/web/settings/api-keys/([^"]+)"', created.text)
        assert key_match is not None
        revoked = client.delete(f"/web/settings/api-keys/{key_match.group(1)}", headers=HX)
        assert revoked.status_code == 200
        assert raw_key[:12] not in revoked.text

        client.cookies.clear()
        bearer = client.get("/api/files", headers={"Authorization": f"Bearer {raw_key}"})
        assert bearer.status_code == 401


def test_disabled_provider_settings_notice(tmp_path: Path) -> None:
    app, _, _ = build_web_test_app(tmp_path, provider="disabled")
    with TestClient(app) as client:
        modal = client.get("/web/settings", headers=HX)
        assert modal.status_code == 200
        assert "auth.provider: local" in modal.text

        created = client.post("/web/settings/api-keys", headers=HX, data={"name": "x"})
        assert created.status_code == 200
        assert "bg-red-50" in created.text
