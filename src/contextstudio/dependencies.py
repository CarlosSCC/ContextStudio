from typing import Annotated

from fastapi import Depends, Header, Request

from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import AuthorizationError
from contextstudio.domain.models import AuthenticatedUser
from contextstudio.ports.interfaces import AuthPort

_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


async def get_current_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    hx_request: Annotated[str | None, Header()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> AuthenticatedUser:
    auth_port: AuthPort = request.app.state.auth_port
    bearer: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
    session_cookie = request.cookies.get("cs_session")

    # Enforce CSRF header when a state-changing request relies on a browser session cookie
    if (
        bearer is None
        and session_cookie is not None
        and request.method in _STATE_CHANGING_METHODS
        and hx_request != "true"
        and not x_csrf_token
    ):
        raise AuthorizationError("Missing CSRF header (HX-Request or X-CSRF-Token).")

    return await auth_port.resolve_user(bearer_token=bearer, session_cookie=session_cookie)


async def require_admin(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthenticatedUser:
    if user.role != "admin":
        raise AuthorizationError("Administrator privileges required.")
    return user


def get_auth_port(request: Request) -> AuthPort:
    port: AuthPort = request.app.state.auth_port
    return port


def get_ingestion_service(request: Request) -> IngestionService:
    svc: IngestionService = request.app.state.ingestion_service
    return svc


def get_retrieval_service(request: Request) -> RetrievalService:
    svc: RetrievalService = request.app.state.retrieval_service
    return svc
