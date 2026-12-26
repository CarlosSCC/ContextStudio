from datetime import UTC, datetime

from contextstudio.domain.exceptions import AuthorizationError
from contextstudio.domain.models import ApiKeyRecord, AuthenticatedUser, UserRecord


class DisabledAuthAdapter:
    """Zero-friction local development auth adapter resolving callers to the default admin user."""

    def __init__(self, default_tenant_id: str = "default") -> None:
        self._default_user = AuthenticatedUser(
            user_id="00000000-0000-0000-0000-000000000001",
            username="admin",
            tenant_id=default_tenant_id,
            role="admin",
        )

    async def bootstrap(self) -> None:
        return None

    async def resolve_user(
        self, bearer_token: str | None = None, session_cookie: str | None = None
    ) -> AuthenticatedUser:
        return self._default_user

    async def authenticate_password(self, username: str, password: str) -> AuthenticatedUser:
        return self._default_user

    def create_session_token(self, user: AuthenticatedUser) -> str:
        return "disabled-mode-session"

    async def create_user(
        self, actor: AuthenticatedUser, username: str, password: str, role: str = "member"
    ) -> UserRecord:
        raise AuthorizationError("User management requires auth.provider='local'.")

    async def list_users(self, actor: AuthenticatedUser) -> list[UserRecord]:
        return [
            UserRecord(
                user_id=self._default_user.user_id,
                username=self._default_user.username,
                password_hash="",
                tenant_id=self._default_user.tenant_id,
                role="admin",
                is_active=True,
                created_at=datetime.now(UTC),
            )
        ]

    async def issue_api_key(self, actor: AuthenticatedUser, name: str) -> tuple[ApiKeyRecord, str]:
        raise AuthorizationError("API key generation requires auth.provider='local'.")

    async def list_api_keys(self, actor: AuthenticatedUser) -> list[ApiKeyRecord]:
        return []

    async def revoke_api_key(self, actor: AuthenticatedUser, key_id: str) -> bool:
        return False
