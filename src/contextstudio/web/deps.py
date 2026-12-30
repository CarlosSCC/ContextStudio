"""Shared dependencies and helpers for the server-driven web (Jinja2 + HTMX) layer.

The web package is a *driving adapter*: it may import FastAPI and invoke ``core``
services, but it must never import ``adapters`` or vendor SDKs. All services are
pulled off ``app.state`` exactly like the JSON API layer.
"""

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from contextstudio.config import Settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import AuthenticationError
from contextstudio.domain.models import AuthenticatedUser
from contextstudio.ports.interfaces import AuthPort


def resolve_templates_dir(configured: str) -> Path:
    """Resolve the Jinja2 templates directory in a Docker- and dev-safe way.

    Resolution order:
      1. ``configured`` as an absolute path, if it exists.
      2. ``configured`` relative to the current working directory
         (Docker ``WORKDIR=/app`` + ``COPY templates ./templates``; dev run from repo root).
      3. A repo-root guess relative to this source file (editable installs).
    """
    candidate = Path(configured)
    if candidate.is_absolute() and candidate.is_dir():
        return candidate

    cwd_candidate = Path.cwd() / candidate
    if cwd_candidate.is_dir():
        return cwd_candidate

    # src/contextstudio/web/deps.py -> parents[3] == repo root (editable install only).
    repo_root_candidate = Path(__file__).resolve().parents[3] / candidate
    if repo_root_candidate.is_dir():
        return repo_root_candidate

    # Fall back to the cwd candidate so the failure surfaces a clear missing-path error.
    return cwd_candidate


def build_templates(settings: Settings) -> Jinja2Templates:
    """Construct the Jinja2Templates instance (autoescaping on by default)."""
    return Jinja2Templates(directory=str(resolve_templates_dir(settings.app.templates_dir)))


def get_templates(request: Request) -> Jinja2Templates:
    templates: Jinja2Templates = request.app.state.templates
    return templates


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_auth_port(request: Request) -> AuthPort:
    port: AuthPort = request.app.state.auth_port
    return port


def get_ingestion_service(request: Request) -> IngestionService:
    svc: IngestionService = request.app.state.ingestion_service
    return svc


def get_retrieval_service(request: Request) -> RetrievalService:
    svc: RetrievalService = request.app.state.retrieval_service
    return svc


def is_hx_request(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def auth_disabled(request: Request) -> bool:
    return get_settings(request).auth.provider == "disabled"


async def resolve_optional_user(request: Request) -> AuthenticatedUser | None:
    """Resolve the caller from the session cookie (or Bearer), or ``None`` if unauthenticated."""
    auth_port = get_auth_port(request)
    authorization = request.headers.get("authorization")
    bearer: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
    session_cookie = request.cookies.get("cs_session")
    try:
        return await auth_port.resolve_user(bearer_token=bearer, session_cookie=session_cookie)
    except AuthenticationError:
        return None
