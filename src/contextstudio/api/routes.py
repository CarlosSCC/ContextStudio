from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse, StreamingResponse

from contextstudio.api.schemas import (
    CollectionItemResponse,
    CollectionsResponse,
    FileItemResponse,
    PaginatedFilesResponse,
    QueryMatchResponse,
    QueryRequest,
    QueryResponse,
    TextIngestRequest,
    UploadResponse,
)
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import AuthorizationError
from contextstudio.domain.models import AuthenticatedUser, FileRecord
from contextstudio.ports.interfaces import AuthPort

router = APIRouter(prefix="/api", tags=["rag"])

_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _to_file_response(rec: FileRecord) -> FileItemResponse:
    return FileItemResponse(
        file_id=rec.file_id,
        tenant_id=rec.tenant_id,
        uploaded_by=rec.uploaded_by,
        filename=rec.filename,
        content_type=rec.content_type,
        file_size_bytes=rec.file_size_bytes,
        collection_name=rec.collection_name,
        status=rec.status,
        chunk_count=rec.chunk_count,
        embedding_model=rec.embedding_model,
        error_message=rec.error_message,
        created_at=rec.created_at,
    )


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


def get_ingestion_service(request: Request) -> IngestionService:
    svc: IngestionService = request.app.state.ingestion_service
    return svc


def get_retrieval_service(request: Request) -> RetrievalService:
    svc: RetrievalService = request.app.state.retrieval_service
    return svc


@router.post("/upload", response_model=UploadResponse)
async def upload_document(
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ingestion: Annotated[IngestionService, Depends(get_ingestion_service)],
    file: Annotated[UploadFile, File(...)],
    collection_name: Annotated[str, Form()] = "general",
) -> JSONResponse:
    raw_bytes = await file.read()
    outcome = await ingestion.prepare_file_upload(
        user=user,
        raw_filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        file_bytes=raw_bytes,
        collection_name=collection_name.strip() or "general",
    )

    if outcome.duplicate:
        payload = UploadResponse(
            status="skipped",
            duplicate=True,
            message="File already indexed or processing in this collection.",
            file=_to_file_response(outcome.record),
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=payload.model_dump(mode="json"))

    background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, raw_bytes)
    payload = UploadResponse(
        status="processing",
        duplicate=False,
        file=_to_file_response(outcome.record),
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED, content=payload.model_dump(mode="json")
    )


@router.post("/ingest/text", response_model=UploadResponse)
async def ingest_raw_text(
    body: TextIngestRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ingestion: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> JSONResponse:
    outcome, encoded = await ingestion.prepare_text_ingestion(
        user=user,
        text=body.text,
        collection_name=body.collection_name.strip(),
        source_label=body.source_label,
    )

    if outcome.duplicate:
        payload = UploadResponse(
            status="skipped",
            duplicate=True,
            message="Identical text snippet already indexed or processing in this collection.",
            file=_to_file_response(outcome.record),
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=payload.model_dump(mode="json"))

    background_tasks.add_task(ingestion.process_uploaded_file, outcome.record, encoded)
    payload = UploadResponse(
        status="processing",
        duplicate=False,
        file=_to_file_response(outcome.record),
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED, content=payload.model_dump(mode="json")
    )


@router.get("/files", response_model=PaginatedFilesResponse)
async def list_files(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    collection_name: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedFilesResponse:
    records, total = await retrieval.list_files(
        user=user, collection_name=collection_name, limit=limit, offset=offset
    )
    return PaginatedFilesResponse(
        items=[_to_file_response(r) for r in records],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/files/{file_id}/download")
async def download_file(
    file_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> StreamingResponse:
    record, stream = await retrieval.get_download_stream(user=user, file_id=file_id)
    headers = {"Content-Disposition": f'attachment; filename="{record.filename}"'}
    return StreamingResponse(stream, media_type=record.content_type, headers=headers)


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    file_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> None:
    await retrieval.delete_file(user=user, file_id=file_id)


@router.get("/collections", response_model=CollectionsResponse)
async def list_collections(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> CollectionsResponse:
    cols = await retrieval.list_collections(user=user)
    return CollectionsResponse(
        collections=[
            CollectionItemResponse(name=c.name, chunk_count=c.chunk_count, metadata=c.metadata)
            for c in cols
        ]
    )


@router.post("/query", response_model=QueryResponse)
async def query_knowledge_base(
    body: QueryRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> QueryResponse:
    matches = await retrieval.search(
        user=user,
        query=body.query,
        collection_name=body.collection_name,
        n_results=body.n_results,
    )
    return QueryResponse(
        query=body.query,
        matches=[
            QueryMatchResponse(
                chunk_id=m.chunk_id,
                text=m.text,
                score=m.score,
                source_filename=m.source_filename,
                file_id=m.file_id,
                download_url=f"/api/files/{m.file_id}/download",
            )
            for m in matches
        ],
    )
