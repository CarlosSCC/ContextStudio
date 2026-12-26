from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

FileStatus = Literal["processing", "indexed", "failed"]
UserRole = Literal["admin", "member"]


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    user_id: str
    username: str
    tenant_id: str
    role: UserRole


@dataclass(frozen=True, slots=True)
class FileRecord:
    file_id: str
    tenant_id: str
    uploaded_by: str
    filename: str
    content_type: str
    file_size_bytes: int
    sha256_hash: str
    minio_key: str
    collection_name: str
    status: FileStatus
    chunk_count: int
    embedding_model: str
    created_at: datetime
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class TextChunk:
    chunk_id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SearchResult:
    chunk_id: str
    text: str
    score: float
    source_filename: str
    file_id: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CollectionInfo:
    name: str
    chunk_count: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UserRecord:
    user_id: str
    username: str
    password_hash: str
    tenant_id: str
    role: UserRole
    is_active: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApiKeyRecord:
    key_id: str
    user_id: str
    name: str
    key_prefix: str
    key_hash: str
    created_at: datetime
    last_used_at: datetime | None = None
