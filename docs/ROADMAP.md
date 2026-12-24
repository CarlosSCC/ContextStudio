# ContextStudio — Phased Implementation Roadmap

Follow milestones sequentially. Do not proceed to the next milestone until all **Definition of Done** checks pass.

---

## Milestone 1: Infrastructure, Config & Project Skeleton
**Goal:** Establish the repository layout, 12-factor configuration, and multi-container Docker Compose stack.

### Tasks
- [ ] Create `src/contextstudio/` package hierarchy (`domain/`, `ports/`, `core/`, `adapters/`, `api/`, `web/`, `mcp/`).
- [ ] Create `pyproject.toml` with dependencies (`fastapi`, `uvicorn[standard]`, `pydantic-settings`, `chromadb-client`, `boto3`, `aiosqlite`, `pypdf`, `jinja2`, `python-multipart`, `mcp`, `httpx`).
- [ ] Implement `src/contextstudio/config.py` using `pydantic-settings` and create `.env.example`.
- [ ] Create `Dockerfile` (multi-stage slim Python 3.11 image) and `docker-compose.yml` running:
  - `chromadb` (`chromadb/chroma:latest` on port `8000`)
  - `minio` (`minio/minio:latest` on ports `9000` API / `9001` Console, auto-creating default bucket)
  - `contextstudio` (FastAPI app on port `8080`)
- [ ] Implement `GET /health` verifying connectivity to SQLite, MinIO, and ChromaDB.

### Definition of Done
- Running `docker compose up --build` starts all three services cleanly with healthy status checks.
- `curl http://localhost:8080/health` returns `200 OK` with `"status": "healthy"`.

---

## Milestone 2: Domain Models, Ports & Infrastructure Adapters
**Goal:** Build clean Hexagonal boundaries and concrete adapters without coupling business logic to vendor SDKs.

### Tasks
- [ ] Define domain entities (`FileRecord`, `TextChunk`, `SearchResult`, `CollectionInfo`) and domain exceptions in `src/contextstudio/domain/`.
- [ ] Define `Protocol` interfaces in `src/contextstudio/ports/` (`BlobStoragePort`, `VectorStorePort`, `EmbedderPort`, `MetadataRepositoryPort`).
- [ ] Implement `MinioBoto3Adapter` (wrapping `boto3` calls in `asyncio.to_thread`).
- [ ] Implement `ChromaHttpAdapter` (using `chromadb.AsyncHttpClient` with mandatory `tenant_id` metadata filters).
- [ ] Implement `SqliteAsyncAdapter` (using `aiosqlite` with auto-migration on startup and composite unique constraint).
- [ ] Implement `AsyncBatchEmbedderAdapter` (supporting configurable OpenAI-compatible/Ollama HTTP API or local deterministic/SentenceTransformer fallback with `asyncio.Semaphore`).

### Definition of Done
- Unit/integration tests verify each adapter against live Docker containers (or mocks) independently.
- Zero imports of `boto3`, `chromadb`, or `aiosqlite` exist outside `src/contextstudio/adapters/`.

---

## Milestone 3: Core Ingestion & Retrieval Services + REST API
**Goal:** Implement the end-to-end write pipeline (deduplication -> MinIO -> extract -> chunk -> parallel embed -> Chroma) and read/download endpoints.

### Tasks
- [ ] Implement `DocumentExtractor` utility supporting `.pdf` (`pypdf`), `.txt`, and `.md` with configurable sliding-window chunking.
- [ ] Implement `IngestionService` in `src/contextstudio/core/ingestion.py` (streaming SHA-256 hash, duplicate check, MinIO upload, background async processing).
- [ ] Implement `RetrievalService` in `src/contextstudio/core/retrieval.py` (query embedding, tenant-filtered vector search, MinIO file stream proxy).
- [ ] Wire REST endpoints in `src/contextstudio/api/routes.py` (`/api/upload`, `/api/files`, `/api/files/{id}/download`, `/api/collections`, `/api/query`).

### Definition of Done
- Uploading a PDF via `POST /api/upload` stores the raw PDF in MinIO, updates SQLite status to `indexed`, and populates vectors in ChromaDB.
- Re-uploading the exact same PDF returns `"duplicate": true` without creating duplicate vectors.
- `GET /api/files/{id}/download` downloads the original intact PDF.

---

## Milestone 4: Server-Driven Web Dashboard (Jinja2 + HTMX)
**Goal:** Deliver a zero-JS-build web interface at `http://localhost:8080/` for managing files, inspecting collections, and testing semantic search.

### Tasks
- [ ] Create `templates/base.html` with Tailwind CSS and HTMX CDN links.
- [ ] Create `templates/index.html` and `templates/partials/` (`upload_result.html`, `files_table.html`, `file_row.html`, `collections_list.html`, `search_results.html`).
- [ ] Implement `src/contextstudio/web/routes.py` handling `HX-Request` partial responses and live `hx-trigger="every 2s"` polling while files are `processing`.

### Definition of Done
- Opening `http://localhost:8080/` displays collections, uploaded file history with timestamps, status badges, and working download buttons.
- Uploading a file updates the table dynamically without a full browser page reload.

---

## Milestone 5: Scoped Read-Only MCP Server & Polish
**Goal:** Expose read-only agent tools at `/mcp` and finalize portfolio documentation.

### Tasks
- [ ] Implement `src/contextstudio/mcp/server.py` using `FastMCP` registering only `list_knowledge_collections`, `search_knowledge_base`, and `recall_chat_memory`.
- [ ] Mount the MCP ASGI app onto FastAPI at `/mcp`.
- [ ] Verify end-to-end connection using MCP Inspector or Claude Desktop configuration.
- [ ] Update `README.md` with actual screenshots/curl examples and finalize `pytest` suite.

### Definition of Done
- An MCP client can connect to `http://localhost:8080/mcp`, list tools, and query indexed documents with source file provenance.
- No write or delete tools are exposed on the MCP endpoint.
