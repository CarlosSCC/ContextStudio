# AGENTS.md — ContextStudio Steering & Guardrails

This file provides mandatory architectural guardrails and workflow conventions for AI coding assistants operating in **ContextStudio**. Read this before creating or modifying any code.

---

## 1. Context Map (Read Relevant Files Per Task)

Before implementing any task, load only the scoped documents relevant to your work:
* **Architectural Invariants & ADRs:** `docs/Project_Context.md`
* **Data Models, API & MCP Contracts:** `docs/API_AND_MCP_SPEC.md`
* **Current Milestone & Acceptance Criteria:** `docs/ROADMAP.md`
* **Hexagonal Boundaries & Dependency Rules:** `.rules/01-architecture.md`
* **Async Python, Concurrency & Logging Rules:** `.rules/02-python-async.md`
* **Jinja2 & HTMX Frontend Rules:** `.rules/03-htmx-ui.md`
* **Testing & Input Security Guardrails:** `.rules/04-testing-and-security.md`

---

## 2. Non-Negotiable Architectural Invariants

1. **Strict Hexagonal Dependency Rule:**
   * Vendor SDKs (`chromadb`, `boto3`, `aiosqlite`, `pypdf`, embedding HTTP clients) **MUST ONLY** be imported inside `src/contextstudio/adapters/`.
   * `src/contextstudio/core/` (domain services & models) and `src/contextstudio/ports/` (`Protocol` interfaces) **MUST NEVER** import vendor SDKs or FastAPI request/response objects.
2. **Mandatory Multi-Tenancy (`tenant_id`):**
   * Every blob storage key (`{tenant_id}/{file_id}_{filename}`), SQLite query, vector metadata payload, and semantic search filter **MUST** require and enforce `tenant_id`. Never allow cross-tenant reads or writes.
3. **Vector Versioning Provenance:**
   * Every indexed chunk **MUST** include `embedding_model`, `chunk_version`, `file_id`, `minio_key`, and `upload_timestamp` in its vector metadata.
4. **Read-Only MCP Surface:**
   * The MCP server mounted at `/mcp` **MUST** remain strictly read-only. Never register tools that upload, mutate, re-index, or delete documents or collections.
5. **Zero-JS Frontend Policy:**
   * Do **NOT** introduce npm, Node.js build steps, React/Vue, or custom `<script>` business logic. All UI interactivity **MUST** use standard HTML, Tailwind CSS (CDN), Jinja2 templates, and **HTMX** attributes.

---

## 3. Repository Layout

```text
src/contextstudio/
├── main.py              # FastAPI app factory, lifespan wiring, router & MCP mounting
├── config.py            # pydantic-settings 12-factor configuration
├── ports/               # Python Protocol interfaces (Blob, Vector, Embedder, Metadata)
├── core/                # Pure domain models, chunkers, ingestion & retrieval services
├── adapters/            # Concrete implementations (MinIO, ChromaDB, SQLite, Embedders)
├── api/                 # JSON REST endpoints (/api/v1/*)
├── web/                 # Server-rendered Jinja2 + HTMX routes (/ & /partials/*)
└── mcp/                 # Read-only FastMCP server & scoped retrieval tools (/mcp)
templates/               # Jinja2 base layouts and HTMX HTML fragments
tests/                   # Unit tests (mocking ports) & integration tests
```

---

## 4. Standard Commands

Use `uv` for dependency and environment management:

```bash
# Install dependencies (including dev tools)
uv sync --all-extras

# Run linter and formatter checks
uv run ruff check .
uv run ruff format --check .

# Run static type checking
uv run mypy src

# Run test suite
uv run pytest

# Start full local stack (ContextStudio + ChromaDB + MinIO)
docker compose up --build
```

`Makefile`
Always run `make check` before completing a milestone or task:
- `make install` — Sync dependencies via `uv sync`
- `make check` — Run full SDLC quality gate (`ruff`, `mypy`, `lint-imports`, `pytest tests/unit`)
- `make up` / `make down` — Start or stop ChromaDB, MinIO, and ContextStudio containers
- `make test-int` — Run integration tests against live Docker containers



---

## 5. Execution Protocol for Agents

1. **Check the Roadmap:** Verify which milestone step in `docs/ROADMAP.md` you are implementing.
2. **Respect Contracts:** Match exact field names, status enums (`uploaded`, `processing`, `indexed`, `failed`), and tool signatures defined in `docs/API_AND_MCP_SPEC.md`.
3. **Keep Changes Atomic:** Implement one cohesive layer or milestone at a time, adding unit tests against `ports/` interfaces before moving on.
