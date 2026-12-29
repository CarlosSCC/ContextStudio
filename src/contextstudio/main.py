from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse, RedirectResponse, Response

from contextstudio.adapters.auth_disabled import DisabledAuthAdapter
from contextstudio.adapters.auth_local import LocalSqliteAuthAdapter
from contextstudio.adapters.chroma_store import ChromaHttpAdapter
from contextstudio.adapters.document_extractor import PypdfTextExtractorAdapter
from contextstudio.adapters.embedder import AsyncBatchEmbedderAdapter
from contextstudio.adapters.minio_storage import MinioBoto3Adapter
from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.api.auth_routes import auth_router
from contextstudio.api.routes import router as api_router
from contextstudio.config import Settings, get_settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ContextStudioError,
    DimensionMismatchError,
    DuplicateFileError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    UnsupportedMediaTypeError,
)
from contextstudio.ports.interfaces import (
    AuthPort,
    BlobStoragePort,
    EmbedderPort,
    MetadataRepositoryPort,
    TextExtractorPort,
    VectorStorePort,
)
from contextstudio.web.routes import web_router


def _status_for_error(exc: ContextStudioError) -> int:
    if isinstance(exc, AuthenticationError):
        return status.HTTP_401_UNAUTHORIZED
    if isinstance(exc, AuthorizationError):
        return status.HTTP_403_FORBIDDEN
    if isinstance(exc, ResourceNotFoundError):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, DuplicateFileError):
        return status.HTTP_409_CONFLICT
    if isinstance(exc, PayloadTooLargeError):
        return status.HTTP_413_CONTENT_TOO_LARGE
    if isinstance(exc, UnsupportedMediaTypeError):
        return status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    if isinstance(exc, DimensionMismatchError):
        return status.HTTP_422_UNPROCESSABLE_ENTITY
    return status.HTTP_400_BAD_REQUEST


def create_app(
    settings: Settings | None = None,
    *,
    storage: BlobStoragePort | None = None,
    metadata_repo: MetadataRepositoryPort | None = None,
    vector_store: VectorStorePort | None = None,
    embedder: EmbedderPort | None = None,
    extractor: TextExtractorPort | None = None,
    auth_port: AuthPort | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    active_storage: BlobStoragePort = storage or MinioBoto3Adapter(cfg.storage)
    active_repo: MetadataRepositoryPort = metadata_repo or SqliteAsyncAdapter(
        cfg.database.sqlite_path
    )
    active_vectors: VectorStorePort = vector_store or ChromaHttpAdapter(cfg.vector_store)
    active_embedder: EmbedderPort = embedder or AsyncBatchEmbedderAdapter(cfg.embeddings)
    active_extractor: TextExtractorPort = extractor or PypdfTextExtractorAdapter()

    active_auth: AuthPort
    if auth_port is not None:
        active_auth = auth_port
    elif cfg.auth.provider == "local":
        active_auth = LocalSqliteAuthAdapter(
            repo=active_repo,
            config=cfg.auth.local,
            session_secret_key=cfg.app.session_secret_key,
        )
    else:
        active_auth = DisabledAuthAdapter(default_tenant_id=cfg.auth.local.default_tenant_id)

    ingestion_service = IngestionService(
        storage=active_storage,
        metadata_repo=active_repo,
        vector_store=active_vectors,
        embedder=active_embedder,
        extractor=active_extractor,
        max_upload_mb=cfg.app.max_upload_mb,
    )
    retrieval_service = RetrievalService(
        storage=active_storage,
        metadata_repo=active_repo,
        vector_store=active_vectors,
        embedder=active_embedder,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await active_repo.initialize()
        await active_auth.bootstrap()
        await ingestion_service.recover_stuck_jobs()
        await active_storage.ensure_bucket()
        yield

    app = FastAPI(title="ContextStudio", version="0.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.auth_port = active_auth
    app.state.ingestion_service = ingestion_service
    app.state.retrieval_service = retrieval_service

    @app.exception_handler(ContextStudioError)
    async def domain_exception_handler(request: Request, exc: ContextStudioError) -> Response:
        if not request.url.path.startswith(("/api", "/mcp")) and isinstance(
            exc, AuthenticationError
        ):
            if request.headers.get("hx-request") == "true":
                return Response(status_code=401, headers={"HX-Redirect": "/login"})
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        return JSONResponse(
            status_code=_status_for_error(exc),
            content={"detail": exc.message, "code": exc.code},
        )

    app.include_router(api_router)
    app.include_router(auth_router)
    app.include_router(web_router)

    @app.get("/health", tags=["system"])
    async def health_check() -> JSONResponse:
        services: dict[str, Any] = {}
        overall_healthy = True

        try:
            await active_repo.initialize()
            services["sqlite"] = "ok"
        except Exception as exc:
            services["sqlite"] = f"error: {exc}"
            overall_healthy = False

        try:
            await active_storage.ensure_bucket()
            services["minio"] = "ok"
        except Exception as exc:
            services["minio"] = f"error: {exc}"
            overall_healthy = False

        try:
            url = f"http://{cfg.vector_store.host}:{cfg.vector_store.port}/api/v2/heartbeat"
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
            services["vector_store"] = "ok"
        except Exception as exc:
            services["vector_store"] = f"error: {exc}"
            overall_healthy = False

        code = status.HTTP_200_OK if overall_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=code,
            content={"status": "healthy" if overall_healthy else "degraded", "services": services},
        )

    return app


app = create_app()
