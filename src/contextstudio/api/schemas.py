from datetime import datetime
from typing import Any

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
