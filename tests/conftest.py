from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi import FastAPI

from contextstudio.adapters.sqlite_repo import SqliteAsyncAdapter
from contextstudio.config import AppConfig, AuthConfig, DatabaseConfig, LocalAuthConfig, Settings
from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import (
    AuthenticationError,
    DimensionMismatchError,
    ResourceNotFoundError,
)
from contextstudio.domain.models import (
    AuthenticatedUser,
    CollectionInfo,
    FileRecord,
    FileStatus,
    SearchResult,
    TextChunk,
)
from contextstudio.main import create_app


class FakeBlobStorage:
    """In-memory implementation of BlobStoragePort."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.bucket_ensured: bool = False

    async def ensure_bucket(self) -> None:
        self.bucket_ensured = True

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    async def download_stream(self, key: str) -> AsyncIterator[bytes]:
        if key not in self.objects:
            raise ResourceNotFoundError(f"Object not found in storage: {key}")
        data, _ = self.objects[key]
        yield data

    async def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)


class FakeMetadataRepo:
    """In-memory implementation of MetadataRepositoryPort."""

    def __init__(self) -> None:
        self.records: dict[str, FileRecord] = {}
        self.initialized: bool = False

    async def initialize(self) -> None:
        self.initialized = True

    async def get_file_by_hash(
        self, tenant_id: str, collection_name: str, sha256_hash: str
    ) -> FileRecord | None:
        for rec in self.records.values():
            if (
                rec.tenant_id == tenant_id
                and rec.collection_name == collection_name
                and rec.sha256_hash == sha256_hash
            ):
                return rec
        return None

    async def get_file_by_id(self, tenant_id: str, file_id: str) -> FileRecord | None:
        rec = self.records.get(file_id)
        if rec is None or rec.tenant_id != tenant_id:
            return None
        return rec

    async def upsert_file(self, record: FileRecord) -> None:
        existing = await self.get_file_by_hash(
            record.tenant_id, record.collection_name, record.sha256_hash
        )
        if existing is not None and existing.file_id != record.file_id:
            del self.records[existing.file_id]
        self.records[record.file_id] = record

    async def update_file_status(
        self,
        tenant_id: str,
        file_id: str,
        status: FileStatus,
        chunk_count: int = 0,
        error_message: str | None = None,
    ) -> None:
        rec = await self.get_file_by_id(tenant_id, file_id)
        if rec is not None:
            self.records[file_id] = replace(
                rec, status=status, chunk_count=chunk_count, error_message=error_message
            )

    async def list_files(
        self,
        tenant_id: str,
        collection_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FileRecord], int]:
        filtered = [
            r
            for r in self.records.values()
            if r.tenant_id == tenant_id
            and (collection_name is None or r.collection_name == collection_name)
        ]
        filtered.sort(key=lambda r: r.created_at, reverse=True)
        return filtered[offset : offset + limit], len(filtered)

    async def delete_file(self, tenant_id: str, file_id: str) -> bool:
        rec = await self.get_file_by_id(tenant_id, file_id)
        if rec is None:
            return False
        del self.records[file_id]
        return True

    async def mark_stuck_processing_as_failed(self, reason: str) -> int:
        updated = 0
        for file_id, rec in list(self.records.items()):
            if rec.status == "processing":
                self.records[file_id] = replace(rec, status="failed", error_message=reason)
                updated += 1
        return updated


class FakeVectorStore:
    """In-memory implementation of VectorStorePort with tenant isolation & dimension checks."""

    def __init__(self) -> None:
        self.collections: dict[tuple[str, str], dict[str, Any]] = {}

    async def upsert_chunks(
        self,
        tenant_id: str,
        collection_name: str,
        chunks: list[TextChunk],
        embeddings: list[list[float]],
        embedding_model: str,
        embedding_dimensions: int,
    ) -> None:
        if not chunks:
            return
        key = (tenant_id, collection_name)
        if key not in self.collections:
            self.collections[key] = {
                "dimensions": embedding_dimensions,
                "model": embedding_model,
                "items": {},
            }
        col = self.collections[key]
        if col["dimensions"] != embedding_dimensions:
            raise DimensionMismatchError(
                f"Expected {col['dimensions']} dims, got {embedding_dimensions}"
            )
        for chunk, emb in zip(chunks, embeddings, strict=True):
            col["items"][chunk.chunk_id] = {
                "chunk": chunk,
                "embedding": emb,
                "tenant_id": tenant_id,
            }

    async def query(
        self,
        tenant_id: str,
        collection_name: str,
        query_embedding: list[float],
        n_results: int,
        embedding_model: str,
        embedding_dimensions: int,
    ) -> list[SearchResult]:
        key = (tenant_id, collection_name)
        if key not in self.collections:
            raise ResourceNotFoundError(f"Collection '{collection_name}' not found.")
        col = self.collections[key]
        if col["dimensions"] != embedding_dimensions:
            raise DimensionMismatchError(
                f"Expected {col['dimensions']} dims, got {embedding_dimensions}"
            )

        results: list[SearchResult] = []
        for entry in list(col["items"].values())[:n_results]:
            chunk: TextChunk = entry["chunk"]
            results.append(
                SearchResult(
                    chunk_id=chunk.chunk_id,
                    text=chunk.text,
                    score=0.95,
                    source_filename=str(chunk.metadata.get("source_filename", "unknown")),
                    file_id=str(chunk.metadata.get("file_id", "")),
                    metadata=dict(chunk.metadata),
                )
            )
        return results

    async def delete_by_file_id(self, tenant_id: str, collection_name: str, file_id: str) -> None:
        key = (tenant_id, collection_name)
        if key not in self.collections:
            return
        items = self.collections[key]["items"]
        to_delete = [
            cid for cid, entry in items.items() if entry["chunk"].metadata.get("file_id") == file_id
        ]
        for cid in to_delete:
            del items[cid]

    async def list_collections(self, tenant_id: str) -> list[CollectionInfo]:
        return [
            CollectionInfo(
                name=col_name,
                chunk_count=len(col_data["items"]),
                metadata={"embedding_dimensions": col_data["dimensions"]},
            )
            for (t_id, col_name), col_data in self.collections.items()
            if t_id == tenant_id
        ]


class FakeEmbedder:
    """Deterministic Fake Embedder."""

    def __init__(self, model_name: str = "fake-mini", dimensions: int = 8) -> None:
        self._model_name = model_name
        self._dimensions = dimensions
        self.should_fail: bool = False

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self.should_fail:
            raise RuntimeError("Simulated embedding provider failure")
        return [[0.1] * self._dimensions for _ in texts]


class FakeTextExtractor:
    """Simple whitespace-splitting fake extractor."""

    async def extract_and_chunk(
        self, data: bytes, filename: str, chunk_size: int = 1000, chunk_overlap: int = 150
    ) -> list[str]:
        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            return []
        return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


class FakeAuthProvider:
    """Maps bearer tokens to users in unit tests."""

    def __init__(self, users_by_token: dict[str, AuthenticatedUser]) -> None:
        self._users = users_by_token

    async def resolve_user(
        self, bearer_token: str | None = None, session_cookie: str | None = None
    ) -> AuthenticatedUser:
        token = bearer_token or session_cookie
        if not token or token not in self._users:
            raise AuthenticationError("Invalid or missing credentials")
        return self._users[token]


@pytest.fixture
def tenant_a_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="user-a", username="alice", tenant_id="tenant-alpha", role="admin"
    )


@pytest.fixture
def tenant_b_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id="user-b", username="bob", tenant_id="tenant-beta", role="member"
    )


@pytest.fixture
def fake_storage() -> FakeBlobStorage:
    return FakeBlobStorage()


@pytest.fixture
def fake_repo() -> FakeMetadataRepo:
    return FakeMetadataRepo()


@pytest.fixture
def fake_vectors() -> FakeVectorStore:
    return FakeVectorStore()


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def fake_extractor() -> FakeTextExtractor:
    return FakeTextExtractor()


@pytest.fixture
def ingestion_service(
    fake_storage: FakeBlobStorage,
    fake_repo: FakeMetadataRepo,
    fake_vectors: FakeVectorStore,
    fake_embedder: FakeEmbedder,
    fake_extractor: FakeTextExtractor,
) -> IngestionService:
    return IngestionService(
        storage=fake_storage,
        metadata_repo=fake_repo,
        vector_store=fake_vectors,
        embedder=fake_embedder,
        extractor=fake_extractor,
        max_upload_mb=1,
    )


@pytest.fixture
def retrieval_service(
    fake_storage: FakeBlobStorage,
    fake_repo: FakeMetadataRepo,
    fake_vectors: FakeVectorStore,
    fake_embedder: FakeEmbedder,
) -> RetrievalService:
    return RetrievalService(
        storage=fake_storage,
        metadata_repo=fake_repo,
        vector_store=fake_vectors,
        embedder=fake_embedder,
    )


def build_web_test_app(
    tmp_path: Path,
    provider: Literal["disabled", "local"] = "local",
    max_upload_mb: int = 50,
) -> tuple[FastAPI, SqliteAsyncAdapter, FakeVectorStore]:
    """App with real SQLite repo + auth adapter and fake infra, for web route tests."""
    db_path = str(tmp_path / "web_test.db")
    repo = SqliteAsyncAdapter(db_path)
    vectors = FakeVectorStore()
    settings = Settings(
        app=AppConfig(max_upload_mb=max_upload_mb),
        database=DatabaseConfig(sqlite_path=db_path),
        auth=AuthConfig(
            provider=provider,
            local=LocalAuthConfig(
                bootstrap_admin_username="admin",
                bootstrap_admin_password="strong-admin-password",
                default_tenant_id="acme",
            ),
        ),
    )
    app = create_app(
        settings,
        storage=FakeBlobStorage(),
        metadata_repo=repo,
        vector_store=vectors,
        embedder=FakeEmbedder(),
        extractor=FakeTextExtractor(),
    )
    return app, repo, vectors
