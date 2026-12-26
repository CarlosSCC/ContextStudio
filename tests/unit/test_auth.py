from pathlib import Path

import pytest

from contextstudio.adapters.auth_local import LocalSqliteAuthAdapter
from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.config import LocalAuthConfig
from contextstudio.domain.exceptions import AuthenticationError, AuthorizationError


async def test_local_auth_bootstrap_login_and_api_keys(tmp_path: Path) -> None:
    repo = SqliteAsyncAdapter(str(tmp_path / "auth_test.db"))
    await repo.initialize()

    cfg = LocalAuthConfig(
        bootstrap_admin_username="admin",
        bootstrap_admin_password="dummmy",
        default_tenant_id="acme",
    )
    auth = LocalSqliteAuthAdapter(repo=repo, config=cfg, session_secret_key="dummmy")

    # 1. Bootstrap creates admin once
    await auth.bootstrap()
    await auth.bootstrap()  # Second call is a safe no-op
    assert await repo.count_users() == 1

    # 2. Password login & signed session cookie
    admin = await auth.authenticate_password("admin", "dummmy")
    assert admin.tenant_id == "acme"
    assert admin.role == "admin"

    cookie = auth.create_session_token(admin)
    resolved_via_cookie = await auth.resolve_user(session_cookie=cookie)
    assert resolved_via_cookie.user_id == admin.user_id

    with pytest.raises(AuthenticationError):
        await auth.authenticate_password("admin", "wrong-password")

    # 3. Admin creates a member sub-user
    member_rec = await auth.create_user(admin, "jdoe", "member-pass-123", role="member")
    member = await auth.authenticate_password("jdoe", "member-pass-123")
    assert member.tenant_id == "acme"
    assert member.role == "member"

    # Member cannot create other users
    with pytest.raises(AuthorizationError):
        await auth.create_user(member, "evil", "pass1234")

    # 4. Issue & resolve Personal API Key
    key_rec, raw_key = await auth.issue_api_key(member, "Claude Desktop")
    assert raw_key.startswith("cs_live_")
    assert key_rec.key_hash != raw_key

    resolved_via_key = await auth.resolve_user(bearer_token=raw_key)
    assert resolved_via_key.user_id == member_rec.user_id

    # Revoke key
    assert await auth.revoke_api_key(member, key_rec.key_id) is True
    with pytest.raises(AuthenticationError):
        await auth.resolve_user(bearer_token=raw_key)
