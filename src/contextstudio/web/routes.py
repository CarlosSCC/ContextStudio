from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from contextstudio.config import Settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.dependencies import (
    get_auth_port,
    get_current_user,
    get_ingestion_service,
    get_retrieval_service,
)
from contextstudio.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ContextStudioError,
    ResourceNotFoundError,
)
from contextstudio.domain.models import AuthenticatedUser, SearchResult
from contextstudio.ports.interfaces import AuthPort

web_router = APIRouter(tags=["web"])

_TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))


def _is_hx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def _redirect(request: Request, url: str) -> Response:
    if _is_hx(request):
        response = Response(status_code=status.HTTP_200_OK)
        response.headers["HX-Redirect"] = url
        return response
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)


def _html(
    request: Request,
    template_name: str,
    context: dict[str, Any],
    status_code: int = status.HTTP_200_OK,
) -> Response:
    response = templates.TemplateResponse(request, template_name, context, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


def _settings_partial_context(
    request: Request,
    user: AuthenticatedUser,
    *,
    settings_error: str | None = None,
    created_raw_key: str | None = None,
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    return {
        "user": user,
        "auth_provider": settings.auth.provider,
        "auth_management_enabled": settings.auth.provider == "local",
        "api_keys": [],
        "users": [],
        "settings_error": settings_error,
        "created_raw_key": created_raw_key,
    }


async def _dashboard_context(
    request: Request,
    user: AuthenticatedUser,
    auth_port: AuthPort,
    retrieval: RetrievalService,
    *,
    collection_name: str | None = None,
    limit: int = 50,
    offset: int = 0,
    upload_result: dict[str, Any] | None = None,
    search_result: dict[str, Any] | None = None,
    settings_error: str | None = None,
    created_raw_key: str | None = None,
    modal_open: bool = False,
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    auth_management_enabled = settings.auth.provider == "local"

    collections = await retrieval.list_collections(user=user)
    files, total = await retrieval.list_files(
        user=user, collection_name=collection_name, limit=limit, offset=offset
    )
    api_keys: list[Any] = []
    users: list[Any] = []
    if auth_management_enabled:
        api_keys = await auth_port.list_api_keys(user)
        if user.role == "admin":
            users = await auth_port.list_users(user)

    return {
        "user": user,
        "auth_provider": settings.auth.provider,
        "auth_management_enabled": auth_management_enabled,
        "collections": collections,
        "files": files,
        "total": total,
        "limit": limit,
        "offset": offset,
        "collection_name": collection_name or "",
        "api_keys": api_keys,
        "users": users,
        "upload_result": upload_result,
        "search_result": search_result,
        "settings_error": settings_error,
        "created_raw_key": created_raw_key,
        "modal_open": modal_open,
    }


async def _render_dashboard(
    request: Request,
    user: AuthenticatedUser,
    auth_port: AuthPort,
    retrieval: RetrievalService,
    **kwargs: Any,
) -> Response:
    context = await _dashboard_context(request, user, auth_port, retrieval, **kwargs)
    return _html(request, "index.html", context)


@web_router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
) -> Response:
    settings: Settings = request.app.state.settings
    if settings.auth.provider == "disabled":
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    try:
        await auth_port.resolve_user(session_cookie=request.cookies.get("cs_session"))
    except AuthenticationError:
        return _html(
            request,
            "login.html",
            {
                "user": None,
                "error": None,
                "auth_provider": settings.auth.provider,
                "auth_management_enabled": False,
            },
        )
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@web_router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    settings: Settings = request.app.state.settings
    if settings.auth.provider == "disabled":
        return _redirect(request, "/")

    try:
        user = await auth_port.authenticate_password(username, password)
    except AuthenticationError as exc:
        return _html(
            request,
            "login.html",
            {
                "user": None,
                "error": exc.message,
                "auth_provider": settings.auth.provider,
                "auth_management_enabled": False,
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    token = auth_port.create_session_token(user)
    response = _redirect(request, "/")
    response.set_cookie(
        key="cs_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.app.cookie_secure,
        max_age=settings.auth.local.session_ttl_hours * 3600,
    )
    return response


@web_router.post("/logout")
async def logout_submit(
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> Response:
    settings: Settings = request.app.state.settings
    destination = "/" if settings.auth.provider == "disabled" else "/login"
    response = _redirect(request, destination)
    response.delete_cookie(
        key="cs_session",
        httponly=True,
        samesite="lax",
        secure=settings.app.cookie_secure,
    )
    return response


@web_router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    return await _render_dashboard(request, user, auth_port, retrieval)


@web_router.post("/web/upload", response_class=HTMLResponse)
async def web_upload(
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    ingestion: Annotated[IngestionService, Depends(get_ingestion_service)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    file: Annotated[UploadFile, File(...)],
    collection_name: Annotated[str, Form()] = "general",
) -> Response:
    clean_collection = collection_name.strip() or "general"
    raw_bytes = await file.read()
    try:
        outcome = await ingestion.prepare_file_upload(
            user=user,
            raw_filename=file.filename,
            content_type=file.content_type or "application/octet-stream",
            file_bytes=raw_bytes,
            collection_name=clean_collection,
        )
    except ContextStudioError as exc:
        upload_result = {
            "error": exc.message,
            "duplicate": False,
            "file": None,
            "message": None,
        }
        if _is_hx(request):
            return _html(request, "partials/upload_result.html", upload_result)
        return await _render_dashboard(
            request,
            user,
            auth_port,
            retrieval,
            upload_result=upload_result,
        )

    if not outcome.duplicate:
        background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, raw_bytes)

    upload_result = {
        "error": None,
        "duplicate": outcome.duplicate,
        "file": outcome.record,
        "message": (
            "File already indexed or processing in this collection." if outcome.duplicate else None
        ),
    }
    if _is_hx(request):
        response = _html(request, "partials/upload_result.html", upload_result)
        response.headers["HX-Trigger"] = "fileUploaded"
        return response
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        upload_result=upload_result,
    )


@web_router.get("/web/files", response_class=HTMLResponse)
async def web_files(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    collection_name: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    clean_collection = (collection_name or "").strip() or None
    items, total = await retrieval.list_files(
        user=user,
        collection_name=clean_collection,
        limit=limit,
        offset=offset,
    )
    if _is_hx(request):
        return _html(
            request,
            "partials/files_table.html",
            {
                "items": items,
                "total": total,
                "limit": limit,
                "offset": offset,
                "collection_name": clean_collection or "",
            },
        )
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        collection_name=clean_collection,
        limit=limit,
        offset=offset,
    )


@web_router.get("/web/files/{file_id}/row", response_class=HTMLResponse)
async def web_file_row(
    file_id: str,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    try:
        file_record = await retrieval.get_file(user=user, file_id=file_id)
    except ResourceNotFoundError:
        if _is_hx(request):
            return Response(status_code=status.HTTP_200_OK, content="")
        return await _render_dashboard(request, user, auth_port, retrieval)

    if _is_hx(request):
        return _html(request, "partials/file_row.html", {"file": file_record})
    return await _render_dashboard(request, user, auth_port, retrieval)


@web_router.get("/web/collections", response_class=HTMLResponse)
async def web_collections(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    collections = await retrieval.list_collections(user=user)
    if _is_hx(request):
        return _html(request, "partials/collections_list.html", {"collections": collections})
    return await _render_dashboard(request, user, auth_port, retrieval)


@web_router.post("/web/search", response_class=HTMLResponse)
async def web_search(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    query: Annotated[str, Form()],
    collection_name: Annotated[str, Form()] = "general",
    n_results: Annotated[int, Form(ge=1, le=25)] = 5,
) -> Response:
    clean_query = query.strip()
    clean_collection = collection_name.strip() or "general"
    matches: list[SearchResult] = []
    error: str | None = None
    if not clean_query:
        error = "Search query cannot be empty."
    else:
        try:
            matches = await retrieval.search(
                user=user,
                query=clean_query,
                collection_name=clean_collection,
                n_results=n_results,
            )
        except ContextStudioError as exc:
            error = exc.message

    search_result = {"matches": matches, "error": error, "query": clean_query}
    if _is_hx(request):
        return _html(request, "partials/search_results.html", search_result)
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        search_result=search_result,
    )


async def _settings_context(
    request: Request,
    user: AuthenticatedUser,
    auth_port: AuthPort,
    *,
    settings_error: str | None = None,
    created_raw_key: str | None = None,
) -> dict[str, Any]:
    context = _settings_partial_context(
        request,
        user,
        settings_error=settings_error,
        created_raw_key=created_raw_key,
    )
    if context["auth_management_enabled"]:
        context["api_keys"] = await auth_port.list_api_keys(user)
        if user.role == "admin":
            context["users"] = await auth_port.list_users(user)
    return context


@web_router.get("/web/settings", response_class=HTMLResponse)
async def web_settings(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    if _is_hx(request):
        context = await _settings_context(request, user, auth_port)
        return _html(request, "partials/settings_modal.html", context)
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        modal_open=True,
    )


@web_router.post("/web/settings/api-keys", response_class=HTMLResponse)
async def web_create_api_key(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    name: Annotated[str, Form()] = "Personal API Key",
) -> Response:
    settings_error: str | None = None
    created_raw_key: str | None = None
    try:
        _, created_raw_key = await auth_port.issue_api_key(
            actor=user, name=name.strip() or "Personal API Key"
        )
    except ContextStudioError as exc:
        settings_error = exc.message

    if _is_hx(request):
        context = await _settings_context(
            request,
            user,
            auth_port,
            settings_error=settings_error,
            created_raw_key=created_raw_key,
        )
        return _html(request, "partials/settings_modal.html", context)
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        settings_error=settings_error,
        created_raw_key=created_raw_key,
        modal_open=True,
    )


@web_router.delete("/web/settings/api-keys/{key_id}", response_class=HTMLResponse)
async def web_revoke_api_key(
    key_id: str,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    revoked = await auth_port.revoke_api_key(actor=user, key_id=key_id)
    settings_error = None if revoked else f"API key '{key_id}' not found."

    if _is_hx(request):
        context = await _settings_context(request, user, auth_port, settings_error=settings_error)
        return _html(request, "partials/settings_modal.html", context)
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        settings_error=settings_error,
        modal_open=True,
    )


@web_router.post("/web/settings/users", response_class=HTMLResponse)
async def web_create_user(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(get_auth_port)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    role: Annotated[str, Form()] = "member",
) -> Response:
    if user.role != "admin":
        raise AuthorizationError("Administrator privileges required.")

    settings_error: str | None = None
    try:
        await auth_port.create_user(
            actor=user,
            username=username.strip(),
            password=password,
            role=role,
        )
    except ContextStudioError as exc:
        settings_error = exc.message

    if _is_hx(request):
        context = await _settings_context(request, user, auth_port, settings_error=settings_error)
        return _html(request, "partials/settings_modal.html", context)
    return await _render_dashboard(
        request,
        user,
        auth_port,
        retrieval,
        settings_error=settings_error,
        modal_open=True,
    )
