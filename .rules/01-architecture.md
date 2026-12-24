# Rule 01: Hexagonal Architecture & Dependency Boundaries

## 1. Directory Structure
All application source code lives under `src/contextstudio/` with strict layer separation:

```text
src/contextstudio/
├── config.py              # 12-factor pydantic-settings configuration
├── domain/                # Pure data models, DTOs, exceptions, value objects
├── ports/                 # Typing Protocols (interfaces) for external boundaries
├── core/                  # Pure business logic & orchestration services
├── adapters/              # Concrete vendor/SDK implementations of Ports
├── api/                   # FastAPI REST endpoints & Pydantic request/response schemas
├── web/                   # Jinja2 + HTMX route handlers & template rendering
└── mcp/                   # Read-only FastMCP server & scoped agent tools
```

## 2. The Dependency Rule (Strict Invariant)
Dependencies must **only point inward** toward `domain/` and `ports/`:
* `domain/` imports **nothing** from `contextstudio` (only Python stdlib & `pydantic`).
* `ports/` imports **only** from `domain/` and Python `typing` (`Protocol`).
* `core/` imports **only** from `domain/` and `ports/`. It is **strictly forbidden** to import `chromadb`, `boto3`, `sqlalchemy`, `fastapi`, or vendor embedding SDKs inside `core/`.
* `adapters/` implements `ports/` and is the **only** layer permitted to import third-party infrastructure SDKs (`boto3`, `chromadb`, `aiosqlite`/`sqlalchemy`, `pypdf`, `httpx`).
* `api/`, `web/`, and `mcp/` act as driving adapters: they validate external input, invoke `core/` services via dependency injection, and format outputs.

## 3. Port Interface Contracts
Every external boundary must be defined as a `@runtime_checkable` `typing.Protocol` inside `src/contextstudio/ports/`:
* `BlobStoragePort`: `upload(...)`, `download_stream(...)`, `exists(...)`
* `VectorStorePort`: `upsert_chunks(...)`, `query(...)`, `list_collections(...)`, `get_collection_stats(...)`
* `EmbedderPort`: `embed_batch(texts: list[str]) -> list[list[float]]`
* `MetadataRepositoryPort`: `find_by_hash(...)`, `create_record(...)`, `update_status(...)`, `list_files(...)`, `get_file(...)`

## 4. Schema & Multi-Tenancy Invariants
* **Tenant Isolation:** Every method in `BlobStoragePort`, `VectorStorePort`, and `MetadataRepositoryPort` must require `tenant_id: str` explicitly. Never rely on implicit global defaults in core or adapter layers.
* **Object Key Format:** MinIO keys must always follow `{tenant_id}/{file_id}/{safe_filename}`.
* **Vector Provenance:** Every chunk upserted into `VectorStorePort` must include `tenant_id`, `file_id`, `source_filename`, `minio_key`, `chunk_index`, `embedding_model`, and `chunk_version` in its metadata dictionary.
