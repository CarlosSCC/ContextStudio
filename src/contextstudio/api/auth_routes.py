from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse

from contextstudio.api.routes import get_current_user, require_admin
from contextstudio.api.schemas import (
    ApiKeyCreatedResponse,
    ApiKeyItemResponse,
    CreateApiKeyRequest,
    CreateUserRequest,
    LoginRequest,
    UserProfileResponse,
)
from contextstudio.config import Settings
from contextstudio.domain.exceptions import ResourceNotFoundError
from contextstudio.domain.models import AuthenticatedUser
from contextstudio.ports.interfaces import AuthPort

auth_router = APIRouter(prefix="/api", tags=["auth"])


def get_auth_port(request: Request) -> AuthPort:
    port: AuthPort = request.app.state.auth_port
    return port


@auth_router.post("/auth/login", response_model=UserProfileResponse)
async def login(
    body: LoginRequest,
    request: Request,
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> JSONResponse:
    user = await auth_port.authenticate_password(body.username, body.password)
    token = auth_port.create_session_token(user)
    settings: Settings = request.app.state.settings

    profile = UserProfileResponse(
        user_id=user.user_id,
        username=user.username,
        tenant_id=user.tenant_id,
        role=user.role,
    )
    response = JSONResponse(status_code=status.HTTP_200_OK, content=profile.model_dump(mode="json"))
    response.set_cookie(
        key="cs_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.app.cookie_secure,
        max_age=settings.auth.local.session_ttl_hours * 3600,
    )
    return response


@auth_router.post("/auth/logout")
async def logout() -> JSONResponse:
    response = JSONResponse(status_code=status.HTTP_200_OK, content={"status": "logged_out"})
    response.delete_cookie(key="cs_session", httponly=True, samesite="lax")
    return response


@auth_router.get("/auth/me", response_model=UserProfileResponse)
async def get_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> UserProfileResponse:
    return UserProfileResponse(
        user_id=user.user_id,
        username=user.username,
        tenant_id=user.tenant_id,
        role=user.role,
    )


@auth_router.get("/users", response_model=list[UserProfileResponse])
async def list_tenant_users(
    admin: Annotated[AuthenticatedUser, Depends(require_admin)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> list[UserProfileResponse]:
    users = await auth_port.list_users(admin)
    return [
        UserProfileResponse(
            user_id=u.user_id,
            username=u.username,
            tenant_id=u.tenant_id,
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
        )
        for u in users
    ]


@auth_router.post("/users", response_model=UserProfileResponse, status_code=status.HTTP_201_CREATED)
async def create_tenant_user(
    body: CreateUserRequest,
    admin: Annotated[AuthenticatedUser, Depends(require_admin)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> UserProfileResponse:
    created = await auth_port.create_user(
        actor=admin,
        username=body.username,
        password=body.password,
        role=body.role,
    )
    return UserProfileResponse(
        user_id=created.user_id,
        username=created.username,
        tenant_id=created.tenant_id,
        role=created.role,
        is_active=created.is_active,
        created_at=created.created_at,
    )


@auth_router.get("/api-keys", response_model=list[ApiKeyItemResponse])
async def list_personal_api_keys(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> list[ApiKeyItemResponse]:
    keys = await auth_port.list_api_keys(user)
    return [
        ApiKeyItemResponse(
            key_id=k.key_id,
            name=k.name,
            key_prefix=k.key_prefix,
            created_at=k.created_at,
            last_used_at=k.last_used_at,
        )
        for k in keys
    ]


@auth_router.post(
    "/api-keys", response_model=ApiKeyCreatedResponse, status_code=status.HTTP_201_CREATED
)
async def create_personal_api_key(
    body: CreateApiKeyRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> ApiKeyCreatedResponse:
    record, raw_key = await auth_port.issue_api_key(actor=user, name=body.name)
    return ApiKeyCreatedResponse(
        key_id=record.key_id,
        name=record.name,
        key_prefix=record.key_prefix,
        raw_key=raw_key,
        created_at=record.created_at,
    )


@auth_router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_personal_api_key(
    key_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> None:
    deleted = await auth_port.revoke_api_key(actor=user, key_id=key_id)
    if not deleted:
        raise ResourceNotFoundError(f"API key '{key_id}' not found.")
