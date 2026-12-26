from typing import Any

import chromadb
from chromadb.api import AsyncClientAPI

from contextstudio.config import VectorStoreConfig
from contextstudio.domain.exceptions import DimensionMismatchError, ResourceNotFoundError
from contextstudio.domain.models import CollectionInfo, SearchResult, TextChunk


class ChromaHttpAdapter:
    """Async ChromaDB HTTP adapter with physical tenant namespacing & dimension validation."""

    def __init__(self, config: VectorStoreConfig) -> None:
        self._host = config.host
        self._port = config.port
        self._client: AsyncClientAPI | None = None

    async def _get_client(self) -> AsyncClientAPI:
        if self._client is None:
            self._client = await chromadb.AsyncHttpClient(host=self._host, port=self._port)
        return self._client

    @staticmethod
    def _physical_name(tenant_id: str, collection_name: str) -> str:
        return f"{tenant_id}__{collection_name}"

    @staticmethod
    def _validate_dimensions(
        collection_metadata: dict[str, Any] | None,
        collection_name: str,
        expected_model: str,
        expected_dims: int,
    ) -> None:
        if not collection_metadata:
            return
        stored_dims = collection_metadata.get("embedding_dimensions")
        stored_model = collection_metadata.get("embedding_model")
        if stored_dims is not None and int(stored_dims) != expected_dims:
            raise DimensionMismatchError(
                f"Collection '{collection_name}' expects {stored_dims} dimensions "
                f"(model '{stored_model}'), but active embedder produces {expected_dims} "
                f"dimensions (model '{expected_model}')."
            )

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

        client = await self._get_client()
        phys_name = self._physical_name(tenant_id, collection_name)
        collection = await client.get_or_create_collection(
            name=phys_name,
            metadata={
                "tenant_id": tenant_id,
                "logical_name": collection_name,
                "embedding_model": embedding_model,
                "embedding_dimensions": embedding_dimensions,
                "hnsw:space": "cosine",
            },
        )
        self._validate_dimensions(
            collection.metadata, collection_name, embedding_model, embedding_dimensions
        )

        ids = [c.chunk_id for c in chunks]
        documents = [c.text for c in chunks]
        metadatas: list[dict[str, Any]] = [{**c.metadata, "tenant_id": tenant_id} for c in chunks]

        await collection.upsert(
            ids=ids,
            embeddings=embeddings,  # type: ignore[arg-type]
            documents=documents,
            metadatas=metadatas,  # type: ignore[arg-type]
        )

    async def query(
        self,
        tenant_id: str,
        collection_name: str,
        query_embedding: list[float],
        n_results: int,
        embedding_model: str,
        embedding_dimensions: int,
    ) -> list[SearchResult]:
        client = await self._get_client()
        phys_name = self._physical_name(tenant_id, collection_name)
        try:
            collection = await client.get_collection(name=phys_name)
        except Exception as exc:
            raise ResourceNotFoundError(f"Collection '{collection_name}' not found.") from exc

        self._validate_dimensions(
            collection.metadata, collection_name, embedding_model, embedding_dimensions
        )

        count = await collection.count()
        if count == 0:
            return []

        effective_k = min(n_results, count)
        raw = await collection.query(
            query_embeddings=[query_embedding],  # type: ignore[arg-type]
            n_results=effective_k,
            where={"tenant_id": tenant_id},
            include=["documents", "metadatas", "distances"],
        )

        ids_list = raw.get("ids") or [[]]
        docs_list = raw.get("documents") or [[]]
        metas_list = raw.get("metadatas") or [[]]
        dists_list = raw.get("distances") or [[]]

        results: list[SearchResult] = []
        for idx, chunk_id in enumerate(ids_list[0]):
            doc_text = docs_list[0][idx] if idx < len(docs_list[0]) and docs_list[0][idx] else ""
            meta: dict[str, Any] = (
                dict(metas_list[0][idx])
                if idx < len(metas_list[0]) and metas_list[0][idx] is not None
                else {}
            )
            distance = float(dists_list[0][idx]) if idx < len(dists_list[0]) else 1.0
            # Convert cosine distance [0..2] into a normalized similarity score [0..1]
            similarity = max(0.0, min(1.0, 1.0 - distance))
            results.append(
                SearchResult(
                    chunk_id=str(chunk_id),
                    text=str(doc_text),
                    score=round(similarity, 4),
                    source_filename=str(meta.get("source_filename", "unknown")),
                    file_id=str(meta.get("file_id", "")),
                    metadata=meta,
                )
            )
        return results

    async def delete_by_file_id(self, tenant_id: str, collection_name: str, file_id: str) -> None:
        client = await self._get_client()
        phys_name = self._physical_name(tenant_id, collection_name)
        try:
            collection = await client.get_collection(name=phys_name)
        except Exception:
            return
        await collection.delete(where={"$and": [{"tenant_id": tenant_id}, {"file_id": file_id}]})

    async def list_collections(self, tenant_id: str) -> list[CollectionInfo]:
        client = await self._get_client()
        prefix = f"{tenant_id}__"
        all_cols = await client.list_collections()
        tenant_cols: list[CollectionInfo] = []
        for col in all_cols:
            if col.name.startswith(prefix):
                logical = col.name[len(prefix) :]
                c_obj = await client.get_collection(name=col.name)
                count = await c_obj.count()
                tenant_cols.append(
                    CollectionInfo(
                        name=logical,
                        chunk_count=count,
                        metadata=dict(col.metadata) if col.metadata else {},
                    )
                )
        return tenant_cols
