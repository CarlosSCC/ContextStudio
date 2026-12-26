# ContextStudio — Phased Implementation Roadmap

Follow milestones sequentially. Do not proceed to the next milestone until all **Definition of Done** checks pass.

---

## Milestone 1: Infrastructure, YAML Config & Project Skeleton
**Goal:** Establish the repository layout, YAML + `pydantic-settings` configuration, and multi-container Docker Compose stack.

### Tasks
- [x] Create `src/contextstudio/` package hierarchy (`domain/`, `ports/`, `core/`, `adapters/`, `api/`, `web/`, `mcp/`).
- [x] Implement `src/contextstudio/config.py` loading `config.yaml` with environment variable overrides (`auth.provider: disabled | local | oidc`, storage, vector store, embeddings) and create `config.example.yaml` + `.env.example`.
- [x] Create `Dockerfile` (slim Python 3.14 image using `uv`) and `docker-compose.yml` running:
  - `chromadb` (`chromadb/chroma:latest` on port `8000`)
  - `minio` (`pgsty/minio:latest` on ports `9000` API / `9001` Console, auto-creating default bucket; swappable to RustFS/SeaweedFS via `BlobStoragePort`)
  - `contextstudio` (FastAPI app on port `8080` with mounted `config.yaml`)
- [x] Implement `GET /health` verifying connectivity to SQLite, MinIO, and ChromaDB.
- [x] Create initial `tests/conftest.py` and `tests/unit/test_config.py`.

### Definition of Done
- [x] `docker compose up --build` starts all three services with healthy status checks.
- [x] `curl http://localhost:8080/health` returns `200 OK` with `"status": "healthy"`.
- [x] `make check` exits with code `0` (`ruff`, `mypy`, `lint-imports`, and `pytest tests/unit` green).

---

## Milestone 2: Domain Models, Ports & Infrastructure Adapters
**Goal:** Build Hexagonal boundaries, `AuthPort`, and concrete adapters with embedding dimension validation.

### Tasks
- [ ] Define domain entities (`User`, `ApiKey`, `FileRecord`, `TextChunk`, `SearchResult`, `CollectionInfo`) and domain exceptions (`DimensionMismatchError`, `AuthenticationError`, `AuthorizationError`) in `src/contextstudio/domain/`.
- [ ] Define `Protocol` interfaces in `src/contextstudio/ports/` (`BlobStoragePort`, `VectorStorePort`, `EmbedderPort`, `MetadataRepositoryPort`, `AuthPort`).
- [ ] Implement `MinioBoto3Adapter` (wrapping `boto3` calls in `asyncio.to_thread`).
- [ ] Implement `ChromaHttpAdapter` (`chromadb.AsyncHttpClient` with mandatory `tenant_id` filters and collection embedding-dimension verification on access).
- [ ] Implement `SqliteAsyncAdapter` (`aiosqlite` creating `users`, `api_keys`, and `files` tables with composite unique constraint).
- [ ] Implement `LocalSqliteAuthAdapter` (bootstrapping admin user from `config.yaml` on startup, Argon2/bcrypt password verification, signed session tokens, and SHA-256 API key resolution) plus a `DisabledAuthAdapter` for `provider: disabled`.
- [ ] Implement `AsyncBatchEmbedderAdapter` with bounded concurrency (`asyncio.Semaphore`).
- [ ] Implement in-memory Fake Adapters in `tests/conftest.py` per `.rules/04-testing-and-security.md`.

### Definition of Done
- Unit and integration tests verify every adapter independently.
- `make check` exits with code `0` (zero vendor SDK imports outside `adapters/`).


---

## Milestone 3: Core Services, Auth Dependencies & REST API
**Goal:** Implement the ingestion pipeline, startup crash recovery, file deletion, user/API-key management, and REST endpoints.

### Tasks
- [ ] Implement `DocumentExtractor` supporting `.pdf` (`pypdf`), `.txt`, and `.md` with configurable sliding-window chunking.
- [ ] Implement `IngestionService` in `src/contextstudio/core/ingestion.py`:
  - Streaming SHA-256 deduplication check (allowing retry if existing row `status == 'failed'`).
  - MinIO upload -> async background extraction, parallel embedding, and vector upsert.
  - Startup recovery hook marking any lingering `status == 'processing'` rows as `failed` (`"Interrupted by server restart"`).
- [ ] Implement `RetrievalService` in `src/contextstudio/core/retrieval.py` (tenant-scoped vector search, MinIO download stream proxy, and full cascade `delete_file` removing vectors + MinIO object + SQLite row).
- [ ] Wire FastAPI `get_current_user` / `require_admin` dependencies and all `/api/*` endpoints from `docs/API_AND_MCP_SPEC.md` (including paginated `GET /api/files` and `DELETE /api/files/{id}`).

### Definition of Done
- Full upload -> embed -> query -> download -> delete lifecycle works end-to-end with `auth.provider: local`.
- Cross-tenant access attempts return `404`/`403` in unit tests.
- `make check` exits with code `0`.

---

## Milestone 4: Server-Driven Web Dashboard (Jinja2 + HTMX)
**Goal:** Deliver a zero-JS-build web interface at `http://localhost:8080/` for login, document management, search, and admin user/API-key creation.

### Tasks
- [ ] Create `templates/base.html` with Tailwind CSS and HTMX CDN links.
- [ ] Create `templates/login.html` and HTMX auth routes (`POST /login`, `POST /logout`) when `auth.provider != "disabled"`.
- [ ] Create `templates/index.html` and `templates/partials/` (`upload_result.html`, `files_table.html`, `file_row.html`, `collections_list.html`, `search_results.html`, `settings_modal.html`).
- [ ] Wire live `hx-trigger="every 2s"` status polling on `processing` rows, delete buttons (`hx-delete="/api/files/{id}"`), and admin user + Personal API Key generation forms.

### Definition of Done
- Opening `http://localhost:8080/` redirects unauthenticated users to `/login` when `local` auth is enabled, and renders the full workspace upon login.
- Uploading, polling status, downloading, deleting files, and generating MCP API keys work cleanly with zero custom JavaScript.
- `make check` exits with code `0`.

---

## Milestone 5: Scoped Read-Only MCP Server & Portfolio Polish
**Goal:** Expose Bearer-authenticated read-only agent tools at `/mcp` and finalize repository documentation.

### Tasks
- [ ] Implement `src/contextstudio/mcp/server.py` using `FastMCP` registering exclusively `list_knowledge_collections`, `search_knowledge_base`, and `recall_chat_memory`.
- [ ] Enforce `AuthPort` Bearer token resolution on `/mcp` so connected AI agents are strictly scoped to the API key owner's `tenant_id`.
- [ ] Verify end-to-end connection using MCP Inspector or Claude Desktop configuration.
- [ ] Finalize `README.md` with setup instructions, YAML auth configuration guide, and Claude Desktop MCP config snippet.

### Definition of Done
- An MCP client using a generated `cs_live_...` API key can connect to `http://localhost:8080/mcp` and query only that user's tenant collections.
- No write or delete tools exist on `/mcp`, and `make check` exits with code `0`.