import pytest

from contextstudio.core.ingestion import IngestionService, sanitize_filename
from contextstudio.domain.exceptions import PayloadTooLargeError, UnsupportedMediaTypeError
from contextstudio.domain.models import AuthenticatedUser
from tests.conftest import FakeBlobStorage, FakeEmbedder, FakeMetadataRepo, FakeVectorStore


def test_sanitize_filename_blocks_path_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("my report (final)!.pdf") == "my_report__final__.pdf"
    assert sanitize_filename(None) == "document.txt"


async def test_upload_and_index_happy_path(
    ingestion_service: IngestionService,
    tenant_a_user: AuthenticatedUser,
    fake_storage: FakeBlobStorage,
    fake_repo: FakeMetadataRepo,
    fake_vectors: FakeVectorStore,
) -> None:
    payload = b"Hexagonal architecture keeps core logic independent of vendors."
    outcome = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="notes.md",
        content_type="text/markdown",
        file_bytes=payload,
        collection_name="engineering",
    )

    assert outcome.duplicate is False
    assert outcome.record.status == "processing"
    assert outcome.record.minio_key in fake_storage.objects

    await ingestion_service.process_uploaded_file(outcome.record, payload)

    saved = await fake_repo.get_file_by_id(tenant_a_user.tenant_id, outcome.record.file_id)
    assert saved is not None
    assert saved.status == "indexed"
    assert saved.chunk_count == 1
    assert len(fake_vectors.collections[(tenant_a_user.tenant_id, "engineering")]["items"]) == 1


async def test_deduplication_skips_indexed_file_and_retries_failed_file(
    ingestion_service: IngestionService,
    tenant_a_user: AuthenticatedUser,
    fake_embedder: FakeEmbedder,
    fake_repo: FakeMetadataRepo,
) -> None:
    payload = b"Repeatable document content."

    # 1. First upload fails during embedding
    fake_embedder.should_fail = True
    first = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="spec.txt",
        content_type="text/plain",
        file_bytes=payload,
        collection_name="general",
    )
    await ingestion_service.process_uploaded_file(first.record, payload)
    failed_rec = await fake_repo.get_file_by_id(tenant_a_user.tenant_id, first.record.file_id)
    assert failed_rec is not None
    assert failed_rec.status == "failed"

    # 2. Re-uploading a failed file is allowed and retries cleanly
    fake_embedder.should_fail = False
    retry = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="spec.txt",
        content_type="text/plain",
        file_bytes=payload,
        collection_name="general",
    )
    assert retry.duplicate is False
    await ingestion_service.process_uploaded_file(retry.record, payload)

    # 3. Re-uploading an already indexed file is blocked as duplicate
    dup = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="spec_copy.txt",
        content_type="text/plain",
        file_bytes=payload,
        collection_name="general",
    )
    assert dup.duplicate is True
    assert dup.record.status == "indexed"


async def test_recover_stuck_processing_jobs_on_startup(
    ingestion_service: IngestionService,
    tenant_a_user: AuthenticatedUser,
    fake_repo: FakeMetadataRepo,
) -> None:
    outcome = await ingestion_service.prepare_file_upload(
        user=tenant_a_user,
        raw_filename="stuck.txt",
        content_type="text/plain",
        file_bytes=b"Interrupted mid-flight",
    )
    recovered = await ingestion_service.recover_stuck_jobs()
    assert recovered == 1

    rec = await fake_repo.get_file_by_id(tenant_a_user.tenant_id, outcome.record.file_id)
    assert rec is not None
    assert rec.status == "failed"
    assert rec.error_message == "Interrupted by server restart"


async def test_rejects_oversized_or_unsupported_files(
    ingestion_service: IngestionService,
    tenant_a_user: AuthenticatedUser,
) -> None:
    with pytest.raises(PayloadTooLargeError):
        await ingestion_service.prepare_file_upload(
            user=tenant_a_user,
            raw_filename="huge.txt",
            content_type="text/plain",
            file_bytes=b"x" * (2 * 1024 * 1024),  # 2 MB > 1 MB fixture limit
        )

    with pytest.raises(UnsupportedMediaTypeError):
        await ingestion_service.prepare_file_upload(
            user=tenant_a_user,
            raw_filename="malware.exe",
            content_type="application/octet-stream",
            file_bytes=b"MZ...",
        )
