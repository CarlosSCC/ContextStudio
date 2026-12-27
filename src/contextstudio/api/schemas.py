from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class FileItemResponse(BaseModel):
    file_id: str
    tenant_id: str
    uploaded_by: str
    filename: str
    content_type: str
    file_size_bytes: int
    collection_name: str
    status: str
    chunk_count: int
    embedding_model: str
    error_message: str | None = None
    created_at: datetime


class UploadResponse(BaseModel):
    status: str
    duplicate: bool
    message: str | None = None
    file: FileItemResponse


class PaginatedFilesResponse(BaseModel):
    items: list[FileItemResponse]
    total: int
    limit: int
    offset: int


class CollectionItemResponse(BaseModel):
    name: str
    chunk_count: int
    metadata: dict[str, Any]


class CollectionsResponse(BaseModel):
    collections: list[CollectionItemResponse]


class QueryRequest(BaseModel):
    collection_name: str = Field(default="general", min_length=1, max_length=100)
    query: str = Field(..., min_length=1, max_length=4000)
    n_results: int = Field(default=5, ge=1, le=25)


class QueryMatchResponse(BaseModel):
    chunk_id: str
    text: str
    score: float
    source_filename: str
    file_id: str
    download_url: str


class QueryResponse(BaseModel):
    query: str
    matches: list[QueryMatchResponse]


class TextIngestRequest(BaseModel):
    collection_name: str = Field(default="chat_memory", min_length=1, max_length=100)
    text: str = Field(..., min_length=1)
    source_label: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class UserProfileResponse(BaseModel):
    user_id: str
    username: str
    tenant_id: str
    role: str
    is_active: bool = True
    created_at: datetime | None = None


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    password: str = Field(..., min_length=8, max_length=256)
    role: Literal["admin", "member"] = "member"


class CreateApiKeyRequest(BaseModel):
    name: str = Field(default="Personal API Key", min_length=1, max_length=100)


class ApiKeyItemResponse(BaseModel):
    key_id: str
    name: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None = None


class ApiKeyCreatedResponse(BaseModel):
    key_id: str
    name: str
    key_prefix: str
    raw_key: str
    created_at: datetime
