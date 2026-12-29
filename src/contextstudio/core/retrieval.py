from collections.abc import AsyncIterator

from contextstudio.domain.exceptions import ResourceNotFoundError
from contextstudio.domain.models import AuthenticatedUser, CollectionInfo, FileRecord, SearchResult
from contextstudio.ports.interfaces import (
    BlobStoragePort,
    EmbedderPort,
    MetadataRepositoryPort,
    VectorStorePort,
)


class RetrievalService:
    """Handles tenant-scoped semantic search, file listing, download streaming, and deletion."""

    def __init__(
        self,
        storage: BlobStoragePort,
        metadata_repo: MetadataRepositoryPort,
        vector_store: VectorStorePort,
        embedder: EmbedderPort,
    ) -> None:
        self._storage = storage
        self._repo = metadata_repo
        self._vectors = vector_store
        self._embedder = embedder

    async def list_files(
        self,
        user: AuthenticatedUser,
        collection_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FileRecord], int]:
        return await self._repo.list_files(
            tenant_id=user.tenant_id,
            collection_name=collection_name,
            limit=limit,
            offset=offset,
        )

    async def get_file(self, user: AuthenticatedUser, file_id: str) -> FileRecord:
        record = await self._repo.get_file_by_id(tenant_id=user.tenant_id, file_id=file_id)
        if record is None:
            raise ResourceNotFoundError(f"File '{file_id}' not found.")
        return record

    async def get_download_stream(
        self, user: AuthenticatedUser, file_id: str
    ) -> tuple[FileRecord, AsyncIterator[bytes]]:
        record = await self._repo.get_file_by_id(tenant_id=user.tenant_id, file_id=file_id)
        if record is None:
            raise ResourceNotFoundError(f"File '{file_id}' not found.")
        return record, self._storage.download_stream(record.minio_key)

    async def delete_file(self, user: AuthenticatedUser, file_id: str) -> None:
        record = await self._repo.get_file_by_id(tenant_id=user.tenant_id, file_id=file_id)
        if record is None:
            raise ResourceNotFoundError(f"File '{file_id}' not found.")

        await self._vectors.delete_by_file_id(
            tenant_id=user.tenant_id,
            collection_name=record.collection_name,
            file_id=file_id,
        )
        if not record.minio_key.startswith("inline://"):
            await self._storage.delete_object(record.minio_key)
        await self._repo.delete_file(tenant_id=user.tenant_id, file_id=file_id)

    async def list_collections(self, user: AuthenticatedUser) -> list[CollectionInfo]:
        return await self._vectors.list_collections(tenant_id=user.tenant_id)

    async def search(
        self,
        user: AuthenticatedUser,
        query: str,
        collection_name: str = "general",
        n_results: int = 5,
    ) -> list[SearchResult]:
        query_vectors = await self._embedder.embed_texts([query])
        if not query_vectors:
            return []
        return await self._vectors.query(
            tenant_id=user.tenant_id,
            collection_name=collection_name,
            query_embedding=query_vectors[0],
            n_results=n_results,
            embedding_model=self._embedder.model_name,
            embedding_dimensions=self._embedder.dimensions,
        )
