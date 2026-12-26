import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pwdlib import PasswordHash

from contextstudio.config import LocalAuthConfig
from contextstudio.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ContextStudioError,
)
from contextstudio.domain.models import ApiKeyRecord, AuthenticatedUser, UserRecord, UserRole
from contextstudio.ports.interfaces import MetadataRepositoryPort

logger = logging.getLogger(__name__)


_PLACEHOLDER_PASSWORDS = frozenset({"change-me-now", "admin", "password", "changeme"})


class LocalSqliteAuthAdapter:
    """YAML-bootstrapped local auth supporting Argon2 passwords, signed cookies & API keys."""

    def __init__(
        self,
        repo: MetadataRepositoryPort,
        config: LocalAuthConfig,
        session_secret_key: str,
    ) -> None:
        self._repo = repo
        self._cfg = config
        self._secret = (session_secret_key or secrets.token_hex(32)).encode("utf-8")
        self._hasher = PasswordHash.recommended()

    async def bootstrap(self) -> None:
        if await self._repo.count_users() > 0:
            return
        if not self._cfg.bootstrap_admin_password:
            raise ContextStudioError(
                "auth.local.bootstrap_admin_password must be set when auth.provider is 'local'."
            )
        if self._cfg.bootstrap_admin_password in _PLACEHOLDER_PASSWORDS:
            logger.warning(
                "Security warning: bootstrap_admin_password is using the default placeholder."
            )

        pw_hash = await asyncio.to_thread(self._hasher.hash, self._cfg.bootstrap_admin_password)
        admin = UserRecord(
            user_id=str(uuid4()),
            username=self._cfg.bootstrap_admin_username,
            password_hash=pw_hash,
            tenant_id=self._cfg.default_tenant_id,
            role="admin",
            is_active=True,
            created_at=datetime.now(UTC),
        )
        await self._repo.create_user(admin)
        logger.info("Bootstrapped initial admin user '%s'.", admin.username)

    def create_session_token(self, user: AuthenticatedUser) -> str:
        exp = int((datetime.now(UTC) + timedelta(hours=self._cfg.session_ttl_hours)).timestamp())
        payload = {"sub": user.user_id, "exp": exp}
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii")
        sig = hmac.new(self._secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{b64}.{sig}"

    def _verify_session_token(self, token: str) -> str:
        parts = token.split(".")
        if len(parts) != 2:
            raise AuthenticationError("Malformed session token.")
        b64, sig = parts
        expected_sig = hmac.new(self._secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            raise AuthenticationError("Invalid session signature.")
        try:
            payload = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")))
            if int(payload["exp"]) < int(datetime.now(UTC).timestamp()):
                raise AuthenticationError("Session expired.")
            return str(payload["sub"])
        except AuthenticationError:
            raise
        except Exception as exc:
            raise AuthenticationError("Invalid session payload.") from exc

    async def resolve_user(
        self, bearer_token: str | None = None, session_cookie: str | None = None
    ) -> AuthenticatedUser:
        if bearer_token:
            key_hash = hashlib.sha256(bearer_token.encode("utf-8")).hexdigest()
            api_key = await self._repo.get_api_key_by_hash(key_hash)
            if api_key is None:
                raise AuthenticationError("Invalid API key.")
            user = await self._repo.get_user_by_id(api_key.user_id)
            if user is None or not user.is_active:
                raise AuthenticationError("API key owner account is inactive.")
            await self._repo.touch_api_key(api_key.key_id)
            return AuthenticatedUser(
                user_id=user.user_id,
                username=user.username,
                tenant_id=user.tenant_id,
                role=user.role,
            )

        if session_cookie:
            user_id = self._verify_session_token(session_cookie)
            user = await self._repo.get_user_by_id(user_id)
            if user is None or not user.is_active:
                raise AuthenticationError("User session is invalid or inactive.")
            return AuthenticatedUser(
                user_id=user.user_id,
                username=user.username,
                tenant_id=user.tenant_id,
                role=user.role,
            )

        raise AuthenticationError("Authentication required.")

    async def authenticate_password(self, username: str, password: str) -> AuthenticatedUser:
        user = await self._repo.get_user_by_username(username)
        if user is None or not user.is_active:
            raise AuthenticationError("Invalid username or password.")
        valid = await asyncio.to_thread(self._hasher.verify, password, user.password_hash)
        if not valid:
            raise AuthenticationError("Invalid username or password.")
        return AuthenticatedUser(
            user_id=user.user_id,
            username=user.username,
            tenant_id=user.tenant_id,
            role=user.role,
        )

    async def create_user(
        self, actor: AuthenticatedUser, username: str, password: str, role: str = "member"
    ) -> UserRecord:
        if actor.role != "admin":
            raise AuthorizationError("Only administrators can create users.")
        if await self._repo.get_user_by_username(username) is not None:
            raise ContextStudioError(f"Username '{username}' already exists.", code="CONFLICT")
        valid_role: UserRole = "admin" if role == "admin" else "member"
        pw_hash = await asyncio.to_thread(self._hasher.hash, password)
        new_user = UserRecord(
            user_id=str(uuid4()),
            username=username.strip(),
            password_hash=pw_hash,
            tenant_id=actor.tenant_id,
            role=valid_role,
            is_active=True,
            created_at=datetime.now(UTC),
        )
        await self._repo.create_user(new_user)
        return new_user

    async def list_users(self, actor: AuthenticatedUser) -> list[UserRecord]:
        if actor.role != "admin":
            raise AuthorizationError("Only administrators can list users.")
        return await self._repo.list_users_by_tenant(actor.tenant_id)

    async def issue_api_key(self, actor: AuthenticatedUser, name: str) -> tuple[ApiKeyRecord, str]:
        raw_key = f"cs_live_{secrets.token_urlsafe(32)}"
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        record = ApiKeyRecord(
            key_id=str(uuid4()),
            user_id=actor.user_id,
            name=name.strip() or "Personal API Key",
            key_prefix=raw_key[:12],
            key_hash=key_hash,
            created_at=datetime.now(UTC),
            last_used_at=None,
        )
        await self._repo.create_api_key(record)
        return record, raw_key

    async def list_api_keys(self, actor: AuthenticatedUser) -> list[ApiKeyRecord]:
        return await self._repo.list_api_keys_by_user(actor.user_id)

    async def revoke_api_key(self, actor: AuthenticatedUser, key_id: str) -> bool:
        return await self._repo.delete_api_key(actor.user_id, key_id)
