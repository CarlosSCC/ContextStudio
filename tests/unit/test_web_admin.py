from fastapi.testclient import TestClient

HX = {"HX-Request": "true"}


def _login(client: TestClient, username: str, password: str) -> None:
    resp = client.post("/login", data={"username": username, "password": password})
    assert resp.status_code == 200


def test_settings_modal_renders_for_admin(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.get("/partials/settings", headers=HX)
    assert resp.status_code == 200
    assert "Team members" in resp.text
    assert "Personal API keys" in resp.text
    assert "alice" in resp.text


def test_settings_modal_hides_team_section_for_member(web_client: TestClient) -> None:
    _login(web_client, "bob", "bob-pw")
    resp = web_client.get("/partials/settings", headers=HX)
    assert resp.status_code == 200
    assert "Team members" not in resp.text
    assert "Personal API keys" in resp.text


def test_admin_can_create_user(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    resp = web_client.post(
        "/partials/users",
        headers=HX,
        data={"username": "carol", "password": "carol-pw", "role": "member"},
    )
    assert resp.status_code == 200
    assert "carol" in resp.text
    assert "Added" in resp.text


def test_member_cannot_create_user(web_client: TestClient) -> None:
    _login(web_client, "bob", "bob-pw")
    resp = web_client.post(
        "/partials/users",
        headers=HX,
        data={"username": "mallory", "password": "x", "role": "admin"},
    )
    assert resp.status_code == 403


def test_api_key_revealed_once_then_listed_by_prefix(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    created = web_client.post(
        "/partials/api-keys",
        headers=HX,
        data={"name": "Claude Desktop MCP"},
    )
    assert created.status_code == 200
    assert created.headers.get("HX-Trigger") == "refreshKeys"
    assert "cs_live_" in created.text

    raw_key = "cs_live_" + created.text.split("cs_live_", 1)[1].split("<", 1)[0].strip()

    listed = web_client.get("/partials/api-keys/list", headers=HX)
    assert listed.status_code == 200
    assert "Claude Desktop MCP" in listed.text
    # The full raw key must never reappear in the list view (prefix only).
    assert raw_key not in listed.text


def test_api_key_create_and_revoke(web_client: TestClient) -> None:
    _login(web_client, "alice", "alice-pw")
    web_client.post("/partials/api-keys", headers=HX, data={"name": "temp-key"})

    listed = web_client.get("/partials/api-keys/list", headers=HX)
    assert "temp-key" in listed.text

    # Extract key_id from the revoke button target.
    marker = 'hx-delete="/partials/api-keys/'
    assert marker in listed.text
    key_id = listed.text.split(marker, 1)[1].split('"', 1)[0]

    revoked = web_client.delete(f"/partials/api-keys/{key_id}", headers=HX)
    assert revoked.status_code == 200
    assert "temp-key" not in revoked.text
