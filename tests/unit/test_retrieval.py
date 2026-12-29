import pytest

from contextstudio.core.ingestion import IngestionService
from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import DimensionMismatchError, ResourceNotFoundError
from contextstudio.domain.models import AuthenticatedUser
from tests.conftest import FakeBlobStorage, FakeMetadataRepo, FakeVectorStore


async def test_cross_tenant_isolation_on_search_download_and_delete(
    ingestion_service: IngestionService,
    retrieval_service: RetrievalService,
    tenant_a_user: AuthenticatedUser,
    tenant_b_user: AuthenticatedUser,
) -> None:
    secret_bytes = b"Top secret Alpha roadmap details."
    outcome = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="alpha_secret.txt",
        content_type="text/plain",
        file_bytes=secret_bytes,
        collection_name="general",
    )
    await ingestion_service.process_uploaded_file(outcome.record, secret_bytes)

    # Tenant B cannot see Tenant A's files or collections
    b_files, b_total = await retrieval_service.list_files(user=tenant_b_user)
    assert b_total == 0
    assert b_files == []
    assert await retrieval_service.list_collections(user=tenant_b_user) == []

    # Tenant B gets NotFound when querying, downloading, or deleting Tenant A's resources
    with pytest.raises(ResourceNotFoundError):
        await retrieval_service.search(
            user=tenant_b_user, query="roadmap", collection_name="general"
        )

    with pytest.raises(ResourceNotFoundError):
        await retrieval_service.get_download_stream(
            user=tenant_b_user, file_id=outcome.record.file_id
        )

    with pytest.raises(ResourceNotFoundError):
        await retrieval_service.delete_file(user=tenant_b_user, file_id=outcome.record.file_id)


async def test_get_file_is_tenant_scoped(
    ingestion_service: IngestionService,
    retrieval_service: RetrievalService,
    tenant_a_user: AuthenticatedUser,
    tenant_b_user: AuthenticatedUser,
) -> None:
    content = b"Tenant-scoped lookup content."
    outcome = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="lookup.txt",
        content_type="text/plain",
        file_bytes=content,
        collection_name="general",
    )

    fetched = await retrieval_service.get_file(user=tenant_a_user, file_id=outcome.record.file_id)
    assert fetched.file_id == outcome.record.file_id

    with pytest.raises(ResourceNotFoundError):
        await retrieval_service.get_file(user=tenant_b_user, file_id=outcome.record.file_id)
    with pytest.raises(ResourceNotFoundError):
        await retrieval_service.get_file(user=tenant_a_user, file_id="missing-file-id")


async def test_cascade_delete_removes_vectors_minio_object_and_metadata(
    ingestion_service: IngestionService,
    retrieval_service: RetrievalService,
    tenant_a_user: AuthenticatedUser,
    fake_storage: FakeBlobStorage,
    fake_repo: FakeMetadataRepo,
    fake_vectors: FakeVectorStore,
) -> None:
    content = b"Temporary file to test cascade deletion."
    outcome = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="temp.txt",
        content_type="text/plain",
        file_bytes=content,
        collection_name="docs",
    )
    await ingestion_service.process_uploaded_file(outcome.record, content)

    # Confirm present across all 3 stores
    assert outcome.record.minio_key in fake_storage.objects
    assert len(fake_vectors.collections[(tenant_a_user.tenant_id, "docs")]["items"]) == 1

    # Cascade delete
    await retrieval_service.delete_file(user=tenant_a_user, file_id=outcome.record.file_id)

    assert outcome.record.minio_key not in fake_storage.objects
    assert await fake_repo.get_file_by_id(tenant_a_user.tenant_id, outcome.record.file_id) is None
    assert len(fake_vectors.collections[(tenant_a_user.tenant_id, "docs")]["items"]) == 0


async def test_dimension_mismatch_raises_clear_domain_error(
    ingestion_service: IngestionService,
    tenant_a_user: AuthenticatedUser,
    fake_vectors: FakeVectorStore,
) -> None:
    content = b"Initial 8-dimension document."
    first = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="doc1.txt",
        content_type="text/plain",
        file_bytes=content,
        collection_name="mixed",
    )
    await ingestion_service.process_uploaded_file(first.record, content)

    # Simulate an existing collection having 384 dimensions while embedder produces 8
    fake_vectors.collections[(tenant_a_user.tenant_id, "mixed")]["dimensions"] = 384

    with pytest.raises(DimensionMismatchError):
        await fake_vectors.query(
            tenant_id=tenant_a_user.tenant_id,
            collection_name="mixed",
            query_embedding=[0.1] * 8,
            n_results=3,
            embedding_model="fake-mini",
            embedding_dimensions=8,
        )
