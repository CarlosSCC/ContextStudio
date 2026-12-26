from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from contextstudio.domain.models import (
    ApiKeyRecord,
    AuthenticatedUser,
    CollectionInfo,
    FileRecord,
    FileStatus,
    SearchResult,
    TextChunk,
    UserRecord,
)


@runtime_checkable
class BlobStoragePort(Protocol):
    async def ensure_bucket(self) -> None:
        """Create the configured storage bucket if it does not already exist."""
        ...

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        """Upload raw bytes to object storage at the given key."""
        ...

    def download_stream(self, key: str) -> AsyncIterator[bytes]:
        """Yield chunks of bytes for streaming an object back to a client."""
        ...

    async def delete_object(self, key: str) -> None:
        """Remove an object from storage (no-op if already absent)."""
        ...


@runtime_checkable
class MetadataRepositoryPort(Protocol):
    async def initialize(self) -> None:
        """Create required database tables and indexes if absent."""
        ...

    async def get_file_by_hash(
        self, tenant_id: str, collection_name: str, sha256_hash: str
    ) -> FileRecord | None:
        """Look up an existing file record by tenant, collection, and content hash."""
        ...

    async def get_file_by_id(self, tenant_id: str, file_id: str) -> FileRecord | None:
        """Fetch a single file record scoped strictly to tenant_id."""
        ...

    async def upsert_file(self, record: FileRecord) -> None:
        """Insert a new file record or reset an existing failed record."""
        ...

    async def update_file_status(
        self,
        tenant_id: str,
        file_id: str,
        status: FileStatus,
        chunk_count: int = 0,
        error_message: str | None = None,
    ) -> None:
        """Update ingestion status, chunk count, and optional error details."""
        ...

    async def list_files(
        self,
        tenant_id: str,
        collection_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FileRecord], int]:
        """Return paginated file records and total count for a tenant."""
        ...

    async def delete_file(self, tenant_id: str, file_id: str) -> bool:
        """Delete a file record scoped to tenant_id. Returns True if deleted."""
        ...

    async def mark_stuck_processing_as_failed(self, reason: str) -> int:
        """Startup crash recovery: mark lingering 'processing' rows as 'failed'."""
        ...

    async def count_users(self) -> int:
        """Return total number of registered users."""
        ...

    async def get_user_by_username(self, username: str) -> UserRecord | None:
        """Fetch a user record by unique username."""
        ...

    async def get_user_by_id(self, user_id: str) -> UserRecord | None:
        """Fetch a user record by primary key."""
        ...

    async def create_user(self, user: UserRecord) -> None:
        """Insert a new user record."""
        ...

    async def list_users_by_tenant(self, tenant_id: str) -> list[UserRecord]:
        """List all users belonging to a tenant."""
        ...

    async def create_api_key(self, api_key: ApiKeyRecord) -> None:
        """Persist a new hashed API key."""
        ...

    async def get_api_key_by_hash(self, key_hash: str) -> ApiKeyRecord | None:
        """Look up an API key record by SHA-256 hash."""
        ...

    async def touch_api_key(self, key_id: str) -> None:
        """Update last_used_at timestamp for an API key."""
        ...

    async def list_api_keys_by_user(self, user_id: str) -> list[ApiKeyRecord]:
        """List API keys owned by a user."""
        ...

    async def delete_api_key(self, user_id: str, key_id: str) -> bool:
        """Revoke an API key owned by user_id."""
        ...


@runtime_checkable
class VectorStorePort(Protocol):
    async def upsert_chunks(
        self,
        tenant_id: str,
        collection_name: str,
        chunks: list[TextChunk],
        embeddings: list[list[float]],
        embedding_model: str,
        embedding_dimensions: int,
    ) -> None:
        """Upsert embedded chunks into a tenant-scoped collection, validating dimensions."""
        ...

    async def query(
        self,
        tenant_id: str,
        collection_name: str,
        query_embedding: list[float],
        n_results: int,
        embedding_model: str,
        embedding_dimensions: int,
    ) -> list[SearchResult]:
        """Run semantic similarity search scoped strictly to tenant_id."""
        ...

    async def delete_by_file_id(self, tenant_id: str, collection_name: str, file_id: str) -> None:
        """Delete all vector chunks associated with a specific file_id."""
        ...

    async def list_collections(self, tenant_id: str) -> list[CollectionInfo]:
        """List all collections and chunk counts belonging to tenant_id."""
        ...


@runtime_checkable
class EmbedderPort(Protocol):
    @property
    def model_name(self) -> str:
        """Identifier of the active embedding model."""
        ...

    @property
    def dimensions(self) -> int:
        """Vector dimensionality produced by this embedder."""
        ...

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Compute embedding vectors asynchronously in parallel batches."""
        ...


@runtime_checkable
class AuthPort(Protocol):
    async def bootstrap(self) -> None:
        """Seed initial admin user if configured and database is empty."""
        ...

    async def resolve_user(
        self, bearer_token: str | None = None, session_cookie: str | None = None
    ) -> AuthenticatedUser:
        """Resolve an incoming caller to an AuthenticatedUser or raise AuthenticationError."""
        ...

    async def authenticate_password(self, username: str, password: str) -> AuthenticatedUser:
        """Verify username and pass, returning AuthenticatedUser or raising AuthenticationError."""
        ...

    def create_session_token(self, user: AuthenticatedUser) -> str:
        """Generate a signed, time-limited session cookie token for a user."""
        ...

    async def create_user(
        self, actor: AuthenticatedUser, username: str, password: str, role: str = "member"
    ) -> UserRecord:
        """Create a new sub-user inside the admin actor's tenant."""
        ...

    async def list_users(self, actor: AuthenticatedUser) -> list[UserRecord]:
        """List all users inside the admin actor's tenant."""
        ...

    async def issue_api_key(self, actor: AuthenticatedUser, name: str) -> tuple[ApiKeyRecord, str]:
        """Create a new Personal API Key, returning (record, raw_plaintext_key)."""
        ...

    async def list_api_keys(self, actor: AuthenticatedUser) -> list[ApiKeyRecord]:
        """List Personal API Keys belonging to the actor."""
        ...

    async def revoke_api_key(self, actor: AuthenticatedUser, key_id: str) -> bool:
        """Revoke a Personal API Key owned by the actor."""
        ...


@runtime_checkable
class TextExtractorPort(Protocol):
    async def extract_and_chunk(
        self, data: bytes, filename: str, chunk_size: int = 1000, chunk_overlap: int = 150
    ) -> list[str]:
        """Extract raw text from supported file bytes and split into overlapping chunks."""
        ...
