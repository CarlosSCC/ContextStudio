from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from contextstudio.config import Settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ContextStudioError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    UnsupportedMediaTypeError,
)
from contextstudio.domain.models import AuthenticatedUser, CollectionInfo, UserRecord
from contextstudio.ports.interfaces import AuthPort

_TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

router = APIRouter()

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_PAGE_SIZE = 50
_ALLOWED_ROLES = frozenset({"admin", "member"})


def _human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


templates.env.filters["human_size"] = _human_size


def _status_for_error(exc: ContextStudioError) -> int:
    if isinstance(exc, PayloadTooLargeError):
        return status.HTTP_413_CONTENT_TOO_LARGE
    if isinstance(exc, UnsupportedMediaTypeError):
        return status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    if isinstance(exc, ResourceNotFoundError):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, AuthorizationError):
        return status.HTTP_403_FORBIDDEN
    if exc.code == "CONFLICT":
        return status.HTTP_409_CONFLICT
    return status.HTTP_400_BAD_REQUEST


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _ingestion(request: Request) -> IngestionService:
    return cast(IngestionService, request.app.state.ingestion_service)


def _retrieval(request: Request) -> RetrievalService:
    return cast(RetrievalService, request.app.state.retrieval_service)


def _auth_port(request: Request) -> AuthPort:
    return cast(AuthPort, request.app.state.auth_port)


async def get_web_user(
    request: Request,
    hx_request: Annotated[str | None, Header()] = None,
) -> AuthenticatedUser:
    auth_port = _auth_port(request)
    session_cookie = request.cookies.get("cs_session")
    if request.method in _STATE_CHANGING_METHODS and session_cookie and hx_request != "true":
        raise AuthorizationError("Missing CSRF header (HX-Request).")
    try:
        return await auth_port.resolve_user(session_cookie=session_cookie)
    except AuthenticationError as exc:
        if hx_request == "true":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                headers={"HX-Redirect": "/login"},
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login"},
        ) from exc


async def require_web_admin(
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> AuthenticatedUser:
    if user.role != "admin":
        raise AuthorizationError("Administrator privileges required.")
    return user


def _collection_names(collections: list[CollectionInfo]) -> list[str]:
    names = [c.name for c in collections if c.name != "general"]
    return ["general", *names]


async def _dashboard_context(
    request: Request,
    user: AuthenticatedUser,
    *,
    collection_name: str | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    retrieval = _retrieval(request)
    collections = await retrieval.list_collections(user)
    files, total = await retrieval.list_files(
        user, collection_name=collection_name, limit=_PAGE_SIZE, offset=offset
    )
    return {
        "user": user,
        "collections": collections,
        "collection_names": _collection_names(collections),
        "files": files,
        "total": total,
        "limit": _PAGE_SIZE,
        "offset": offset,
        "active_collection": collection_name or "",
        "search_results": None,
        "search_query": "",
        "search_collection": "general",
        "search_n_results": 5,
        "search_error": None,
        "banner": None,
        "auth_provider": _settings(request).auth.provider,
    }


async def _settings_modal_context(
    request: Request,
    user: AuthenticatedUser,
    *,
    error: str | None = None,
    notice: str | None = None,
    raw_key: str | None = None,
) -> dict[str, Any]:
    auth_port = _auth_port(request)
    users: list[UserRecord] = []
    if user.role == "admin":
        try:
            users = await auth_port.list_users(user)
        except AuthorizationError:
            users = []
    return {
        "user": user,
        "users": users,
        "api_keys": await auth_port.list_api_keys(user),
        "error": error,
        "notice": notice,
        "raw_key": raw_key,
        "auth_provider": _settings(request).auth.provider,
    }


@router.get("/")
async def dashboard(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    ctx = await _dashboard_context(request, user)
    return templates.TemplateResponse(request, "index.html", ctx)


@router.get("/login")
async def login_page(request: Request) -> Response:
    if _settings(request).auth.provider == "disabled":
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    try:
        await _auth_port(request).resolve_user(session_cookie=request.cookies.get("cs_session"))
    except AuthenticationError:
        return templates.TemplateResponse(request, "login.html", {"error": None, "user": None})
    return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/login")
async def login_submit(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    auth_port = _auth_port(request)
    try:
        user = await auth_port.authenticate_password(username, password)
    except AuthenticationError:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Invalid username or password.", "user": None},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    token = auth_port.create_session_token(user)
    settings = _settings(request)
    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="cs_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.app.cookie_secure,
        max_age=settings.auth.local.session_ttl_hours * 3600,
    )
    return response


@router.post("/logout")
async def logout(request: Request) -> Response:
    hx_request = request.headers.get("hx-request") == "true"
    if hx_request:
        response: Response = Response(
            status_code=status.HTTP_200_OK, headers={"HX-Redirect": "/login"}
        )
        response.delete_cookie(key="cs_session", httponly=True, samesite="lax")
        return response
    response = RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="cs_session", httponly=True, samesite="lax")
    return response


@router.get("/web/files")
async def web_files(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    collection_name: Annotated[str | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    collection = collection_name.strip() if collection_name else None
    ctx = await _dashboard_context(request, user, collection_name=collection, offset=offset)
    if request.headers.get("hx-request") == "true":
        return templates.TemplateResponse(request, "partials/files_table.html", ctx)
    return templates.TemplateResponse(request, "index.html", ctx)


@router.get("/web/files/{file_id}/row")
async def web_file_row(
    request: Request,
    file_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    try:
        record = await _retrieval(request).get_file(user, file_id)
    except ResourceNotFoundError:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    return templates.TemplateResponse(
        request, "partials/file_row.html", {"file": record, "user": user}
    )


@router.delete("/web/files/{file_id}")
async def web_delete_file(
    request: Request,
    file_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    try:
        await _retrieval(request).delete_file(user, file_id)
    except ResourceNotFoundError:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    return Response(status_code=status.HTTP_200_OK)


@router.get("/web/collections")
async def web_collections(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    ctx = await _dashboard_context(request, user)
    if request.headers.get("hx-request") == "true":
        return templates.TemplateResponse(request, "partials/collections_list.html", ctx)
    return templates.TemplateResponse(request, "index.html", ctx)


@router.post("/web/upload")
async def web_upload(
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    file: Annotated[UploadFile, File(...)],
    collection_name: Annotated[str, Form()] = "general",
) -> Response:
    ingestion = _ingestion(request)
    raw_bytes = await file.read()
    try:
        outcome = await ingestion.prepare_file_upload(
            user=user,
            raw_filename=file.filename,
            content_type=file.content_type or "application/octet-stream",
            file_bytes=raw_bytes,
            collection_name=collection_name.strip() or "general",
        )
    except ContextStudioError as exc:
        collections = await _retrieval(request).list_collections(user)
        return templates.TemplateResponse(
            request,
            "partials/upload_result.html",
            {
                "banner": {"kind": "error", "message": exc.message},
                "collection_names": _collection_names(collections),
            },
            status_code=_status_for_error(exc),
        )

    if not outcome.duplicate:
        background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, raw_bytes)

    if outcome.duplicate:
        banner = {
            "kind": "duplicate",
            "message": "File already indexed or processing in this collection.",
            "file": outcome.record,
        }
        code = status.HTTP_200_OK
    else:
        banner = {"kind": "success", "message": None, "file": outcome.record}
        code = status.HTTP_202_ACCEPTED

    collections = await _retrieval(request).list_collections(user)
    return templates.TemplateResponse(
        request,
        "partials/upload_result.html",
        {
            "banner": banner,
            "collection_names": _collection_names(collections),
        },
        status_code=code,
        headers={"HX-Trigger": "refreshFiles, refreshCollections"},
    )


@router.post("/web/search")
async def web_search(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    query: Annotated[str, Form(min_length=1, max_length=4000)],
    collection_name: Annotated[str, Form()] = "general",
    n_results: Annotated[int, Form(ge=1, le=25)] = 5,
) -> Response:
    retrieval = _retrieval(request)
    collection = collection_name.strip() or "general"
    search_error: str | None = None
    try:
        results = await retrieval.search(
            user=user, query=query, collection_name=collection, n_results=n_results
        )
    except ResourceNotFoundError:
        results = []
        search_error = f"Collection '{collection}' does not exist yet."
    except ContextStudioError as exc:
        results = []
        search_error = exc.message

    ctx = {
        "user": user,
        "search_results": results,
        "search_query": query,
        "search_collection": collection,
        "search_n_results": n_results,
        "search_error": search_error,
    }
    if request.headers.get("hx-request") == "true":
        return templates.TemplateResponse(request, "partials/search_results.html", ctx)
    full = await _dashboard_context(request, user)
    full.update(ctx)
    return templates.TemplateResponse(request, "index.html", full)


@router.get("/web/settings")
async def web_settings(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    ctx = await _settings_modal_context(request, user)
    return templates.TemplateResponse(request, "partials/settings_modal.html", ctx)


@router.get("/web/settings/close")
async def web_settings_close() -> Response:
    return Response(status_code=status.HTTP_200_OK)


@router.post("/web/settings/users")
async def web_create_user(
    request: Request,
    admin: Annotated[AuthenticatedUser, Depends(require_web_admin)],
    username: Annotated[str, Form(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")],
    password: Annotated[str, Form(min_length=8, max_length=256)],
    role: Annotated[str, Form()] = "member",
) -> Response:
    if role not in _ALLOWED_ROLES:
        return templates.TemplateResponse(
            request,
            "partials/settings_modal.html",
            await _settings_modal_context(
                request, admin, error="Role must be 'admin' or 'member'."
            ),
        )
    try:
        await _auth_port(request).create_user(
            actor=admin, username=username, password=password, role=role
        )
    except ContextStudioError as exc:
        return templates.TemplateResponse(
            request,
            "partials/settings_modal.html",
            await _settings_modal_context(request, admin, error=exc.message),
        )
    return templates.TemplateResponse(
        request,
        "partials/settings_modal.html",
        await _settings_modal_context(request, admin, notice=f"User '{username}' created."),
    )


@router.post("/web/settings/api-keys")
async def web_create_api_key(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    name: Annotated[str, Form(max_length=100)] = "Personal API Key",
) -> Response:
    auth_port = _auth_port(request)
    try:
        _, raw_key = await auth_port.issue_api_key(actor=user, name=name)
    except ContextStudioError as exc:
        return templates.TemplateResponse(
            request,
            "partials/settings_modal.html",
            await _settings_modal_context(request, user, error=exc.message),
        )
    return templates.TemplateResponse(
        request,
        "partials/settings_modal.html",
        await _settings_modal_context(request, user, raw_key=raw_key),
    )


@router.delete("/web/settings/api-keys/{key_id}")
async def web_revoke_api_key(
    request: Request,
    key_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    deleted = await _auth_port(request).revoke_api_key(actor=user, key_id=key_id)
    if not deleted:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    return Response(status_code=status.HTTP_200_OK)
