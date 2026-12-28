from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from contextstudio.config import Settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.deps import (
    get_current_user,
    get_ingestion_service,
    get_retrieval_service,
)
from contextstudio.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ContextStudioError,
)
from contextstudio.domain.models import AuthenticatedUser
from contextstudio.ports.interfaces import AuthPort

web_router = APIRouter(tags=["web"])

_TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))


def _get_auth_port(request: Request) -> AuthPort:
    port: AuthPort = request.app.state.auth_port
    return port


@web_router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    settings: Settings = request.app.state.settings
    if settings.auth.provider == "disabled":
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "login.html", {"user": None, "error": None})


@web_router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    settings: Settings = request.app.state.settings
    try:
        user = await auth_port.authenticate_password(username, password)
    except AuthenticationError as exc:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"user": None, "error": exc.message},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    token = auth_port.create_session_token(user)
    response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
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
async def logout_submit() -> RedirectResponse:
    response = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="cs_session", httponly=True, samesite="lax")
    return response


@web_router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
) -> Response:
    session_cookie = request.cookies.get("cs_session")
    try:
        user = await auth_port.resolve_user(session_cookie=session_cookie)
    except AuthenticationError:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    return templates.TemplateResponse(request, "index.html", {"user": user})


@web_router.post("/partials/upload", response_class=HTMLResponse)
async def partial_upload(
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ingestion: Annotated[IngestionService, Depends(get_ingestion_service)],
    file: Annotated[UploadFile, File(...)],
    collection_name: Annotated[str, Form()] = "general",
) -> HTMLResponse:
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
        return templates.TemplateResponse(
            request,
            "partials/upload_result.html",
            {"error": exc.message, "duplicate": False, "file": None},
        )

    if not outcome.duplicate:
        background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, raw_bytes)

    response = templates.TemplateResponse(
        request,
        "partials/upload_result.html",
        {"error": None, "duplicate": outcome.duplicate, "file": outcome.record},
    )
    response.headers["HX-Trigger"] = "fileUploaded"
    return response


@web_router.get("/partials/files", response_class=HTMLResponse)
async def partial_files_table(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    limit: int = 50,
    offset: int = 0,
) -> HTMLResponse:
    files, total = await retrieval.list_files(user=user, limit=limit, offset=offset)
    return templates.TemplateResponse(
        request,
        "partials/files_table.html",
        {"items": files, "total": total, "limit": limit, "offset": offset},
    )


@web_router.get("/partials/files/{file_id}/row", response_class=HTMLResponse)
async def partial_file_row(
    file_id: str,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    files, _ = await retrieval.list_files(user=user, limit=200, offset=0)
    match = next((f for f in files if f.file_id == file_id), None)
    if match is None:
        return Response(status_code=status.HTTP_200_OK, content="")
    return templates.TemplateResponse(request, "partials/file_row.html", {"file": match})


@web_router.delete("/partials/files/{file_id}", response_class=HTMLResponse)
async def partial_delete_file(
    file_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    await retrieval.delete_file(user=user, file_id=file_id)
    response = Response(status_code=status.HTTP_200_OK, content="")
    response.headers["HX-Trigger"] = "fileDeleted"
    return response


@web_router.get("/partials/collections", response_class=HTMLResponse)
async def partial_collections(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> HTMLResponse:
    collections = await retrieval.list_collections(user=user)
    return templates.TemplateResponse(
        request, "partials/collections_list.html", {"collections": collections}
    )


@web_router.post("/partials/search", response_class=HTMLResponse)
async def partial_search(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    query: Annotated[str, Form()],
    collection_name: Annotated[str, Form()] = "general",
) -> HTMLResponse:
    try:
        matches = await retrieval.search(
            user=user,
            query=query.strip(),
            collection_name=collection_name.strip() or "general",
            n_results=5,
        )
    except ContextStudioError as exc:
        return templates.TemplateResponse(
            request, "partials/search_results.html", {"error": exc.message, "matches": []}
        )

    return templates.TemplateResponse(
        request, "partials/search_results.html", {"error": None, "matches": matches}
    )


@web_router.get("/partials/api-keys", response_class=HTMLResponse)
async def partial_list_api_keys(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    if settings.auth.provider == "disabled":
        return templates.TemplateResponse(
            request, "partials/api_keys_panel.html", {"auth_disabled": True}
        )
    keys = await auth_port.list_api_keys(user)
    return templates.TemplateResponse(
        request,
        "partials/api_keys_panel.html",
        {"auth_disabled": False, "api_keys": keys, "created_raw_key": None, "error": None},
    )


@web_router.post("/partials/api-keys", response_class=HTMLResponse)
async def partial_create_api_key(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
    name: Annotated[str, Form()],
) -> HTMLResponse:
    error: str | None = None
    raw_key: str | None = None
    try:
        _, raw_key = await auth_port.issue_api_key(actor=user, name=name)
    except ContextStudioError as exc:
        error = exc.message

    keys = await auth_port.list_api_keys(user)
    return templates.TemplateResponse(
        request,
        "partials/api_keys_panel.html",
        {"auth_disabled": False, "api_keys": keys, "created_raw_key": raw_key, "error": error},
    )


@web_router.delete("/partials/api-keys/{key_id}", response_class=HTMLResponse)
async def partial_revoke_api_key(
    key_id: str,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
) -> HTMLResponse:
    await auth_port.revoke_api_key(actor=user, key_id=key_id)
    keys = await auth_port.list_api_keys(user)
    return templates.TemplateResponse(
        request,
        "partials/api_keys_panel.html",
        {"auth_disabled": False, "api_keys": keys, "created_raw_key": None, "error": None},
    )


@web_router.get("/partials/users", response_class=HTMLResponse)
async def partial_list_users(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    if settings.auth.provider == "disabled":
        return templates.TemplateResponse(
            request, "partials/users_panel.html", {"auth_disabled": True}
        )

    if user.role != "admin":
        raise AuthorizationError("Administrator privileges required.")

    users = await auth_port.list_users(user)
    return templates.TemplateResponse(
        request,
        "partials/users_panel.html",
        {"auth_disabled": False, "users": users, "error": None},
    )


@web_router.post("/partials/users", response_class=HTMLResponse)
async def partial_create_user(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_port: Annotated[AuthPort, Depends(_get_auth_port)],
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    role: Annotated[str, Form()] = "member",
    hx_request: Annotated[str | None, Header()] = None,
) -> HTMLResponse:
    if user.role != "admin":
        raise AuthorizationError("Administrator privileges required.")

    error: str | None = None
    try:
        await auth_port.create_user(actor=user, username=username, password=password, role=role)
    except ContextStudioError as exc:
        error = exc.message
        users = await auth_port.list_users(user)

    return templates.TemplateResponse(
        request,
        "partials/users_panel.html",
        {"auth_disabled": False, "users": users, "error": error},
    )
