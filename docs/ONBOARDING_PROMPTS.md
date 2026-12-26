# ContextStudio — Collaborator & LLM Session Onboarding Prompts

Use these copy-paste prompts when starting a **brand-new LLM session** (zero chat history).  
**Golden Rule:** Run **1 session per milestone**, verify all checks pass (`make check`), commit to Git, and close the window before starting the next milestone.

---

## How to Use
* **IDE / CLI Agents (Claude Code, Cursor, Windsurf):** Paste the prompt directly—the agent will read the referenced files from disk automatically.
* **Web Chat LLMs (Gemini, ChatGPT, Claude Web):** Attach the exact files listed under **Required Context Files** alongside the prompt.

---

## Milestone 1: Infrastructure, YAML Config & Project Skeleton
**Required Context Files:**
* `AGENTS.md`
* `docs/Project_Context.md`
* `docs/API_AND_MCP_SPEC.md`
* `docs/ROADMAP.md`
* `.rules/01-architecture.md`
* `.rules/04-testing-and-security.md`
* `pyproject.toml`

**Kickoff Prompt:**
> You are joining the **ContextStudio** repository as a Senior Software Engineer. Read `AGENTS.md`, `docs/Project_Context.md`, `docs/API_AND_MCP_SPEC.md`, `.rules/01-architecture.md`, and `.rules/04-testing-and-security.md`.  
>  
> Implement **Milestone 1 (Infrastructure, YAML Config & Project Skeleton)** from `docs/ROADMAP.md`:
> 1. Create the `src/contextstudio/` package hierarchy (`domain/`, `ports/`, `core/`, `adapters/`, `api/`, `web/`, `mcp/`).
> 2. Implement `src/contextstudio/config.py` loading `config.yaml` with environment variable overrides (`auth.provider: disabled | local | oidc`, storage, vector store, embeddings) and generate `config.example.yaml` + `.env.example`.
> 3. Create a multi-stage `Dockerfile` (using `uv`) and `docker-compose.yml` running `chromadb`, `minio` (with automatic default bucket initialization), and `contextstudio` (with mounted `config.yaml`).
> 4. Implement `src/contextstudio/main.py` with `GET /health` checking SQLite, MinIO, and ChromaDB connectivity.
> 5. Create initial `tests/conftest.py` and `tests/unit/test_config.py`.
>  
> Before finishing, verify every **Definition of Done** item passes and ensure `make check` (`ruff`, `mypy`, `lint-imports`, `pytest tests/unit`) exits with code `0`.

---

## Milestone 2: Domain Models, Ports & Infrastructure Adapters
**Required Context Files:**
* `AGENTS.md`
* `docs/Project_Context.md`
* `docs/API_AND_MCP_SPEC.md`
* `docs/ROADMAP.md`
* `.rules/01-architecture.md`
* `.rules/02-python-async.md`
* `.rules/04-testing-and-security.md`

**Kickoff Prompt:**
> You are joining the **ContextStudio** repository as a Senior Software Engineer. Review the attached architecture, async Python, security rules, and API/schema specifications.  
>  
> Implement **Milestone 2 (Domain Models, Ports & Infrastructure Adapters)** from `docs/ROADMAP.md`:
> 1. Define domain models (`User`, `ApiKey`, `FileRecord`, `TextChunk`, `SearchResult`, `CollectionInfo`) and custom exceptions (`DimensionMismatchError`, `AuthenticationError`, `AuthorizationError`) in `src/contextstudio/domain/`.
> 2. Define `Protocol` interfaces in `src/contextstudio/ports/` (`BlobStoragePort`, `VectorStorePort`, `EmbedderPort`, `MetadataRepositoryPort`, `AuthPort`).
> 3. Implement `MinioBoto3Adapter`, `ChromaHttpAdapter` (with mandatory `tenant_id` filtering and collection embedding-dimension verification), `SqliteAsyncAdapter` (`users`, `api_keys`, `files` tables + composite deduplication index), `LocalSqliteAuthAdapter` + `DisabledAuthAdapter`, and `AsyncBatchEmbedderAdapter` inside `src/contextstudio/adapters/`.
> 4. Implement in-memory Fake Adapters (`FakeBlobStorage`, `FakeVectorStore`, `FakeMetadataRepo`, `FakeEmbedder`, `FakeAuthProvider`) in `tests/conftest.py` and write unit/integration tests.
>  
> Ensure zero vendor SDK imports exist outside `src/contextstudio/adapters/` and verify `make check` exits with code `0`.

---

## Milestone 3: Core Services, Auth Dependencies & REST API
**Required Context Files:**
* `AGENTS.md`
* `docs/Project_Context.md`
* `docs/API_AND_MCP_SPEC.md`
* `docs/ROADMAP.md`
* `.rules/01-architecture.md`
* `.rules/02-python-async.md`
* `.rules/04-testing-and-security.md`

**Kickoff Prompt:**
> You are joining the **ContextStudio** repository as a Senior Software Engineer. Review the attached specifications and rules.  
>  
> Implement **Milestone 3 (Core Services, Auth Dependencies & REST API)** from `docs/ROADMAP.md`:
> 1. Implement `DocumentExtractor` (`.pdf`, `.txt`, `.md`) with sliding-window chunking and filename sanitization.
> 2. Implement `IngestionService` in `src/contextstudio/core/ingestion.py` (streaming SHA-256 deduplication with retry support for `failed` rows, MinIO upload, async background embedding/indexing, and startup crash recovery marking lingering `processing` rows as `failed`).
> 3. Implement `RetrievalService` in `src/contextstudio/core/retrieval.py` (tenant-scoped semantic search, MinIO download stream proxy, and full cascade `delete_file`).
> 4. Wire FastAPI auth dependencies (`get_current_user`, `require_admin`) and all `/api/*` endpoints defined in `docs/API_AND_MCP_SPEC.md` (including paginated `GET /api/files` and `DELETE /api/files/{file_id}`).
> 5. Write thorough unit tests in `tests/unit/` covering deduplication, failed-file retry, cascade deletion, and cross-tenant isolation.
>  
> Verify `make check` exits with code `0`.

---

## Milestone 4: Server-Driven Web Dashboard (Jinja2 + HTMX)
**Required Context Files:**
* `AGENTS.md`
* `docs/Project_Context.md`
* `docs/API_AND_MCP_SPEC.md`
* `docs/ROADMAP.md`
* `.rules/03-htmx-ui.md`
* `.rules/04-testing-and-security.md`

**Kickoff Prompt:**
> You are joining the **ContextStudio** repository as a Senior Software Engineer. Review `.rules/03-htmx-ui.md`, `docs/API_AND_MCP_SPEC.md`, and `docs/ROADMAP.md`.  
>  
> Implement **Milestone 4 (Server-Driven Web Dashboard — Jinja2 + HTMX)** from `docs/ROADMAP.md`:
> 1. Create `templates/base.html` (Tailwind CSS + HTMX via CDN, zero custom JavaScript files) and `templates/login.html`.
> 2. Create `templates/index.html` and partial templates in `templates/partials/` (`upload_result.html`, `files_table.html`, `file_row.html`, `collections_list.html`, `search_results.html`, `settings_modal.html`).
> 3. Implement `src/contextstudio/web/routes.py` handling cookie-based login/logout, `HX-Request` partial swaps, live `hx-trigger="every 2s"` status polling while files are `processing`, file download/delete triggers, and admin user + Personal API Key creation modals.
>  
> Verify all HTML partials render cleanly and `make check` exits with code `0`.

---

## Milestone 5: Scoped Read-Only MCP Server & Portfolio Polish
**Required Context Files:**
* `AGENTS.md`
* `docs/Project_Context.md`
* `docs/API_AND_MCP_SPEC.md`
* `docs/ROADMAP.md`
* `.rules/01-architecture.md`
* `.rules/02-python-async.md`
* `README.md`

**Kickoff Prompt:**
> You are joining the **ContextStudio** repository as a Senior Software Engineer. Review `docs/API_AND_MCP_SPEC.md`, `.rules/01-architecture.md`, and `docs/ROADMAP.md`.  
>  
> Implement **Milestone 5 (Scoped Read-Only MCP Server & Portfolio Polish)** from `docs/ROADMAP.md`:
> 1. Implement `src/contextstudio/mcp/server.py` using `FastMCP`, registering exclusively the read-only tools `list_knowledge_collections`, `search_knowledge_base`, and `recall_chat_memory`.
> 2. Enforce `AuthPort` Bearer token resolution on `/mcp` so connected AI agents are strictly scoped to the API key owner's `tenant_id` (falling back to `"default"` only when `auth.provider == "disabled"`).
> 3. Mount the MCP ASGI app onto FastAPI at `/mcp`.
> 4. Add unit tests verifying MCP tool registration (confirming zero write/delete tools exist) and tenant isolation, and finalize `README.md` with Claude Desktop MCP configuration examples.
>  
> Verify `make check` exits with code `0` and all milestones in `docs/ROADMAP.md` are complete.
