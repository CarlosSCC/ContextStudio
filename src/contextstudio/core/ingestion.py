import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from contextstudio.domain.exceptions import PayloadTooLargeError, UnsupportedMediaTypeError
from contextstudio.domain.models import AuthenticatedUser, FileRecord, TextChunk
from contextstudio.ports.interfaces import (
    BlobStoragePort,
    EmbedderPort,
    MetadataRepositoryPort,
    TextExtractorPort,
    VectorStorePort,
)

logger = logging.getLogger(__name__)

_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]")
_ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md"}


def sanitize_filename(raw_filename: str | None) -> str:
    base = Path(raw_filename or "document.txt").name
    sanitized = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return sanitized or "document.txt"


@dataclass(frozen=True, slots=True)
class IngestionOutcome:
    record: FileRecord
    duplicate: bool


class IngestionService:
    """Orchestrates deduplication, object vault upload, extraction, embedding, and indexing."""

    def __init__(
        self,
        storage: BlobStoragePort,
        metadata_repo: MetadataRepositoryPort,
        vector_store: VectorStorePort,
        embedder: EmbedderPort,
        extractor: TextExtractorPort,
        max_upload_mb: int = 50,
    ) -> None:
        self._storage = storage
        self._repo = metadata_repo
        self._vectors = vector_store
        self._embedder = embedder
        self._extractor = extractor
        self._max_bytes = max_upload_mb * 1024 * 1024

    async def recover_stuck_jobs(self) -> int:
        count = await self._repo.mark_stuck_processing_as_failed("Interrupted by server restart")
        if count > 0:
            logger.warning("Recovered %d stuck processing files as failed.", count)
        return count

    async def prepare_file_upload(
        self,
        user: AuthenticatedUser,
        raw_filename: str | None,
        content_type: str,
        file_bytes: bytes,
        collection_name: str = "general",
    ) -> IngestionOutcome:
        if len(file_bytes) > self._max_bytes:
            raise PayloadTooLargeError(
                f"File exceeds maximum allowed size of {self._max_bytes // (1024 * 1024)} MB."
            )

        clean_name = sanitize_filename(raw_filename)
        ext = Path(clean_name).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            raise UnsupportedMediaTypeError(
                f"Unsupported file type '{ext}'. Allowed: .pdf, .txt, .md"
            )

        sha256_hash = hashlib.sha256(file_bytes).hexdigest()
        existing = await self._repo.get_file_by_hash(
            tenant_id=user.tenant_id,
            collection_name=collection_name,
            sha256_hash=sha256_hash,
        )
        if existing is not None and existing.status in {"indexed", "processing"}:
            return IngestionOutcome(record=existing, duplicate=True)

        file_id = str(uuid4())
        minio_key = f"{user.tenant_id}/{file_id}/{clean_name}"
        now = datetime.now(UTC)

        await self._storage.upload_bytes(
            key=minio_key,
            data=file_bytes,
            content_type=content_type or "application/octet-stream",
        )

        record = FileRecord(
            file_id=file_id,
            tenant_id=user.tenant_id,
            uploaded_by=user.username,
            filename=clean_name,
            content_type=content_type or "application/octet-stream",
            file_size_bytes=len(file_bytes),
            sha256_hash=sha256_hash,
            minio_key=minio_key,
            collection_name=collection_name,
            status="processing",
            chunk_count=0,
            embedding_model=self._embedder.model_name,
            created_at=now,
            error_message=None,
        )
        await self._repo.upsert_file(record)
        return IngestionOutcome(record=record, duplicate=False)

    async def process_uploaded_file(self, record: FileRecord, file_bytes: bytes) -> None:
        """Background pipeline: extract -> chunk -> parallel embed -> upsert vectors."""
        try:
            text_segments = await self._extractor.extract_and_chunk(
                data=file_bytes, filename=record.filename
            )
            if not text_segments:
                await self._repo.update_file_status(
                    tenant_id=record.tenant_id,
                    file_id=record.file_id,
                    status="failed",
                    error_message="No extractable text found in document.",
                )
                return

            chunks = [
                TextChunk(
                    chunk_id=f"{record.file_id}_chunk_{idx}",
                    text=segment,
                    metadata={
                        "tenant_id": record.tenant_id,
                        "file_id": record.file_id,
                        "source_filename": record.filename,
                        "minio_key": record.minio_key,
                        "chunk_index": idx,
                        "upload_timestamp": record.created_at.isoformat(),
                        "embedding_model": self._embedder.model_name,
                        "chunk_version": "v1",
                    },
                )
                for idx, segment in enumerate(text_segments)
            ]

            embeddings = await self._embedder.embed_texts([c.text for c in chunks])
            await self._vectors.upsert_chunks(
                tenant_id=record.tenant_id,
                collection_name=record.collection_name,
                chunks=chunks,
                embeddings=embeddings,
                embedding_model=self._embedder.model_name,
                embedding_dimensions=self._embedder.dimensions,
            )

            await self._repo.update_file_status(
                tenant_id=record.tenant_id,
                file_id=record.file_id,
                status="indexed",
                chunk_count=len(chunks),
            )
        except Exception as exc:
            logger.exception("Ingestion failed for file_id=%s", record.file_id)
            await self._repo.update_file_status(
                tenant_id=record.tenant_id,
                file_id=record.file_id,
                status="failed",
                error_message=str(exc),
            )

    async def prepare_text_ingestion(
        self,
        user: AuthenticatedUser,
        text: str,
        collection_name: str = "chat_memory",
        source_label: str | None = None,
    ) -> tuple[IngestionOutcome, bytes]:
        encoded = text.encode("utf-8")
        if len(encoded) > self._max_bytes:
            max_bytes = self._max_bytes // (1024 * 1024)
            raise PayloadTooLargeError(
                f"Text payload exceeds maximum allowed size of {max_bytes} MB."
            )

        sha256_hash = hashlib.sha256(encoded).hexdigest()
        existing = await self._repo.get_file_by_hash(
            tenant_id=user.tenant_id,
            collection_name=collection_name,
            sha256_hash=sha256_hash,
        )
        if existing is not None and existing.status in {"indexed", "processing"}:
            return IngestionOutcome(record=existing, duplicate=True), encoded

        file_id = str(uuid4())
        clean_label = sanitize_filename(
            f"{source_label}.txt" if source_label else f"memory_{file_id[:8]}.txt"
        )
        now = datetime.now(UTC)

        record = FileRecord(
            file_id=file_id,
            tenant_id=user.tenant_id,
            uploaded_by=user.username,
            filename=clean_label,
            content_type="text/plain",
            file_size_bytes=len(encoded),
            sha256_hash=sha256_hash,
            minio_key=f"inline://{file_id}",
            collection_name=collection_name,
            status="processing",
            chunk_count=0,
            embedding_model=self._embedder.model_name,
            created_at=now,
            error_message=None,
        )
        await self._repo.upsert_file(record)
        return IngestionOutcome(record=record, duplicate=False), encoded
