import re
from pathlib import Path
from typing import Annotated, Any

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
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from contextstudio.api.routes import (
    get_current_user,
    get_ingestion_service,
    get_retrieval_service,
)
from contextstudio.config import Settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import (
    AuthenticationError,
    ContextStudioError,
    ResourceNotFoundError,
)
from contextstudio.domain.models import (
    ApiKeyRecord,
    AuthenticatedUser,
    FileRecord,
    SearchResult,
    UserRecord,
)
from contextstudio.ports.interfaces import AuthPort

web_router = APIRouter(tags=["web"])
web_auth_router = APIRouter(tags=["web-auth"])

_USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{2,64}$")
_PAGE_SIZE = 20


def _template_dir() -> Path:
    candidates = [Path(__file__).resolve().parents[3] / "templates", Path.cwd() / "templates"]
    for candidate in candidates:
        if (candidate / "base.html").is_file():
            return candidate
    raise RuntimeError("templates directory not found")


templates = Jinja2Templates(directory=str(_template_dir()))


def _is_hx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


async def get_web_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    hx_request: Annotated[str | None, Header()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> AuthenticatedUser:
    try:
        return await get_current_user(request, authorization, hx_request, x_csrf_token)
    except AuthenticationError as exc:
        # HTMX ignores response headers on 3xx, so the HX branch must use 200.
        if hx_request == "true":
            raise HTTPException(
                status_code=200, detail="", headers={"HX-Redirect": "/login"}
            ) from exc
        raise HTTPException(status_code=303, detail="", headers={"Location": "/login"}) from exc


async def get_web_admin(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> AuthenticatedUser:
    if user.role != "admin":
        if _is_hx(request):
            raise HTTPException(status_code=200, detail="", headers={"HX-Redirect": "/"})
        raise HTTPException(status_code=303, detail="", headers={"Location": "/"})
    return user


def _base_context(request: Request, user: AuthenticatedUser | None) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    return {
        "user": user,
        "auth_provider": settings.auth.provider,
        "max_upload_mb": settings.app.max_upload_mb,
    }


def _render(name: str, context: dict[str, Any]) -> str:
    return templates.get_template(name).render(context)


async def _dashboard_context(
    request: Request,
    user: AuthenticatedUser,
    retrieval: RetrievalService,
    *,
    collection_filter: str | None = None,
    limit: int = _PAGE_SIZE,
    offset: int = 0,
    results: list[SearchResult] | None = None,
    error: str | None = None,
    query: str = "",
    search_collection: str = "general",
    n_results: int = 5,
) -> dict[str, Any]:
    files, total = await retrieval.list_files(
        user, collection_name=collection_filter, limit=limit, offset=offset
    )
    collections = await retrieval.list_collections(user)
    return {
        **_base_context(request, user),
        "files": files,
        "total": total,
        "limit": limit,
        "offset": offset,
        "collection_filter": collection_filter,
        "collections": collections,
        "results": results,
        "error": error,
        "query": query,
        "search_collection": search_collection,
        "n_results": n_results,
    }


async def _mutation_response(
    request: Request,
    user: AuthenticatedUser,
    retrieval: RetrievalService,
    *,
    kind: str,
    message: str,
    file: FileRecord | None = None,
) -> Response:
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    parts = [
        _render("partials/upload_result.html", {"kind": kind, "message": message, "file": file})
    ]
    files, total = await retrieval.list_files(user, limit=_PAGE_SIZE, offset=0)
    collections = await retrieval.list_collections(user)
    parts.append(
        _render(
            "partials/oob_refresh.html",
            {
                "refresh_files": True,
                "refresh_collections": True,
                "files": files,
                "total": total,
                "limit": _PAGE_SIZE,
                "offset": 0,
                "collection_filter": None,
                "collections": collections,
            },
        )
    )
    return HTMLResponse("".join(parts))


@web_router.get("/")
async def dashboard(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    context = await _dashboard_context(request, user, retrieval)
    return templates.TemplateResponse(request, "index.html", context)


@web_auth_router.get("/login")
async def login_page(request: Request) -> Response:
    return templates.TemplateResponse(
        request, "login.html", {**_base_context(request, None), "error": None}
    )


@web_auth_router.post("/login")
async def login_submit(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    auth_port: AuthPort = request.app.state.auth_port
    settings: Settings = request.app.state.settings
    try:
        user = await auth_port.authenticate_password(username, password)
    except AuthenticationError:
        context = {
            **_base_context(request, None),
            "error": "Invalid username or password.",
        }
        if _is_hx(request):
            return templates.TemplateResponse(request, "partials/login_form.html", context)
        return templates.TemplateResponse(request, "login.html", context)

    token = auth_port.create_session_token(user)
    response: Response
    if _is_hx(request):
        response = HTMLResponse("", headers={"HX-Redirect": "/"})
    else:
        response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        key="cs_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.app.cookie_secure,
        max_age=settings.auth.local.session_ttl_hours * 3600,
    )
    return response


@web_auth_router.post("/logout")
async def logout_submit(request: Request) -> Response:
    response: Response
    if _is_hx(request):
        response = HTMLResponse("", headers={"HX-Redirect": "/login"})
    else:
        response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(key="cs_session", httponly=True, samesite="lax")
    return response


@web_router.get("/web/files")
async def files_table(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    collection_name: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = _PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    if _is_hx(request):
        files, total = await retrieval.list_files(
            user, collection_name=collection_name, limit=limit, offset=offset
        )
        return templates.TemplateResponse(
            request,
            "partials/files_table.html",
            {
                "files": files,
                "total": total,
                "limit": limit,
                "offset": offset,
                "collection_filter": collection_name,
                "oob": False,
            },
        )
    context = await _dashboard_context(
        request, user, retrieval, collection_filter=collection_name, limit=limit, offset=offset
    )
    return templates.TemplateResponse(request, "index.html", context)


@web_router.get("/web/files/{file_id}/row")
async def file_row(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    file_id: str,
) -> Response:
    try:
        record = await retrieval.get_file(user, file_id)
    except ResourceNotFoundError:
        # Empty 200 removes the row via outerHTML swap, which also stops polling.
        return HTMLResponse("")
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    body = _render("partials/file_row.html", {"file": record})
    if record.status != "processing":
        collections = await retrieval.list_collections(user)
        body += _render("partials/collections_list.html", {"collections": collections, "oob": True})
    return HTMLResponse(body)


@web_router.get("/web/collections")
async def collections_panel(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> Response:
    collections = await retrieval.list_collections(user)
    if _is_hx(request):
        return templates.TemplateResponse(
            request, "partials/collections_list.html", {"collections": collections, "oob": False}
        )
    context = await _dashboard_context(request, user, retrieval)
    return templates.TemplateResponse(request, "index.html", context)


@web_router.post("/web/upload")
async def upload_file(
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    ingestion: Annotated[IngestionService, Depends(get_ingestion_service)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    file: Annotated[UploadFile, File(...)],
    collection_name: Annotated[str, Form()] = "general",
) -> Response:
    raw = await file.read()
    try:
        outcome = await ingestion.prepare_file_upload(
            user=user,
            raw_filename=file.filename,
            content_type=file.content_type or "application/octet-stream",
            file_bytes=raw,
            collection_name=collection_name.strip() or "general",
        )
    except ContextStudioError as exc:
        return await _mutation_response(request, user, retrieval, kind="error", message=exc.message)
    if outcome.duplicate:
        return await _mutation_response(
            request,
            user,
            retrieval,
            kind="duplicate",
            message=(
                f"'{outcome.record.filename}' is already indexed or processing "
                f"in '{outcome.record.collection_name}'."
            ),
        )
    background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, raw)
    return await _mutation_response(
        request,
        user,
        retrieval,
        kind="success",
        message=f"Uploaded '{outcome.record.filename}' — indexing in background.",
        file=outcome.record,
    )


@web_router.post("/web/ingest/text")
async def ingest_text(
    request: Request,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    ingestion: Annotated[IngestionService, Depends(get_ingestion_service)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    text: Annotated[str, Form()],
    collection_name: Annotated[str, Form()] = "chat_memory",
    source_label: Annotated[str, Form()] = "",
) -> Response:
    if not text.strip():
        return await _mutation_response(
            request, user, retrieval, kind="error", message="Text snippet is empty."
        )
    try:
        outcome, encoded = await ingestion.prepare_text_ingestion(
            user=user,
            text=text,
            collection_name=collection_name.strip() or "chat_memory",
            source_label=source_label.strip() or None,
        )
    except ContextStudioError as exc:
        return await _mutation_response(request, user, retrieval, kind="error", message=exc.message)
    if outcome.duplicate:
        return await _mutation_response(
            request,
            user,
            retrieval,
            kind="duplicate",
            message="Identical text snippet already indexed or processing in this collection.",
        )
    background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, encoded)
    return await _mutation_response(
        request,
        user,
        retrieval,
        kind="success",
        message=f"Snippet saved to '{outcome.record.collection_name}' — indexing in background.",
        file=outcome.record,
    )


@web_router.delete("/web/files/{file_id}")
async def delete_file(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    file_id: str,
) -> Response:
    try:
        await retrieval.delete_file(user, file_id)
        message = "File deleted."
    except ResourceNotFoundError:
        message = "File was already deleted."
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    files, total = await retrieval.list_files(user, limit=_PAGE_SIZE, offset=0)
    collections = await retrieval.list_collections(user)
    banner = _render(
        "partials/upload_result.html", {"kind": "info", "message": message, "file": None}
    )
    body = f'<div id="upload-result" hx-swap-oob="true">{banner}</div>' + _render(
        "partials/oob_refresh.html",
        {
            "refresh_files": True,
            "refresh_collections": True,
            "files": files,
            "total": total,
            "limit": _PAGE_SIZE,
            "offset": 0,
            "collection_filter": None,
            "collections": collections,
        },
    )
    return HTMLResponse(body)


@web_router.get("/web/search")
async def search(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    query: str = "",
    collection_name: str = "general",
    n_results: Annotated[int, Query(ge=1, le=25)] = 5,
) -> Response:
    results: list[SearchResult] = []
    error: str | None = None
    cleaned = query.strip()
    target_collection = collection_name.strip() or "general"
    if not cleaned:
        error = "Enter a search query."
    else:
        try:
            results = await retrieval.search(
                user, query=cleaned, collection_name=target_collection, n_results=n_results
            )
        except ContextStudioError as exc:
            error = exc.message
    if _is_hx(request):
        return templates.TemplateResponse(
            request,
            "partials/search_results.html",
            {"results": results, "error": error, "query": cleaned},
        )
    context = await _dashboard_context(
        request,
        user,
        retrieval,
        results=results,
        error=error,
        query=cleaned,
        search_collection=target_collection,
        n_results=n_results,
    )
    return templates.TemplateResponse(request, "index.html", context)


@web_router.get("/web/settings")
async def settings_modal(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    settings: Settings = request.app.state.settings
    auth_port: AuthPort = request.app.state.auth_port
    users: list[UserRecord] = []
    keys: list[ApiKeyRecord] = []
    if settings.auth.provider != "disabled":
        keys = await auth_port.list_api_keys(user)
        if user.role == "admin":
            users = await auth_port.list_users(user)
    return templates.TemplateResponse(
        request,
        "partials/settings_modal.html",
        {
            **_base_context(request, user),
            "users": users,
            "keys": keys,
            "raw_key": None,
            "banner": None,
            "banner_kind": "info",
            "key_banner": None,
            "key_banner_kind": "info",
        },
    )


@web_router.get("/web/settings/close")
async def close_settings(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
) -> Response:
    if _is_hx(request):
        return HTMLResponse("")
    return RedirectResponse("/", status_code=303)


@web_router.post("/web/settings/users")
async def create_user(
    request: Request,
    admin: Annotated[AuthenticatedUser, Depends(get_web_admin)],
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    role: Annotated[str, Form()] = "member",
) -> Response:
    auth_port: AuthPort = request.app.state.auth_port
    banner_kind = "info"
    if not _USERNAME_PATTERN.match(username):
        banner = "Username must be 2-64 characters (letters, digits, . _ -)."
        banner_kind = "error"
    elif not 8 <= len(password) <= 256:
        banner = "Password must be 8-256 characters."
        banner_kind = "error"
    elif role not in {"member", "admin"}:
        banner = "Invalid role."
        banner_kind = "error"
    else:
        try:
            await auth_port.create_user(
                actor=admin, username=username, password=password, role=role
            )
            banner = f"User '{username}' created."
        except ContextStudioError as exc:
            banner = exc.message
            banner_kind = "error"
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    users = await auth_port.list_users(admin)
    return templates.TemplateResponse(
        request,
        "partials/user_list.html",
        {"users": users, "banner": banner, "banner_kind": banner_kind},
    )


@web_router.post("/web/settings/api-keys")
async def create_api_key(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    name: Annotated[str, Form()] = "Personal API Key",
) -> Response:
    settings: Settings = request.app.state.settings
    auth_port: AuthPort = request.app.state.auth_port
    raw_key: str | None = None
    key_banner: str | None = None
    key_banner_kind = "info"
    cleaned = name.strip() or "Personal API Key"
    if len(cleaned) > 100:
        key_banner = "Key name must be at most 100 characters."
        key_banner_kind = "error"
    else:
        try:
            _, raw_key = await auth_port.issue_api_key(actor=user, name=cleaned)
        except ContextStudioError as exc:
            key_banner = exc.message
            key_banner_kind = "error"
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    keys: list[ApiKeyRecord] = []
    if settings.auth.provider != "disabled":
        keys = await auth_port.list_api_keys(user)
    return templates.TemplateResponse(
        request,
        "partials/api_keys_panel.html",
        {
            "keys": keys,
            "raw_key": raw_key,
            "key_banner": key_banner,
            "key_banner_kind": key_banner_kind,
        },
    )


@web_router.delete("/web/settings/api-keys/{key_id}")
async def revoke_api_key(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_web_user)],
    key_id: str,
) -> Response:
    settings: Settings = request.app.state.settings
    auth_port: AuthPort = request.app.state.auth_port
    try:
        deleted = await auth_port.revoke_api_key(actor=user, key_id=key_id)
        key_banner = "API key revoked." if deleted else "API key not found."
        key_banner_kind = "info" if deleted else "error"
    except ContextStudioError as exc:
        key_banner = exc.message
        key_banner_kind = "error"
    if not _is_hx(request):
        return RedirectResponse("/", status_code=303)
    keys: list[ApiKeyRecord] = []
    if settings.auth.provider != "disabled":
        keys = await auth_port.list_api_keys(user)
    return templates.TemplateResponse(
        request,
        "partials/api_keys_panel.html",
        {
            "keys": keys,
            "raw_key": None,
            "key_banner": key_banner,
            "key_banner_kind": key_banner_kind,
        },
    )
