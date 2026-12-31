# ContextStudio

[![CI Quality Gate](https://github.com/CarlosSCC/ContextStudio/actions/workflows/ci.yml/badge.svg)](https://github.com/CarlosSCC/ContextStudio/actions/workflows/ci.yml)
![Python 3.14+](https://shields.io)
![FastAPI](https://shields.io)
![MCP Ready](https://shields.io)
![Architecture](https://shields.io)
![License: MIT](https://shields.io)

> Self-hosted RAG ingestion gateway, S3-compatible document vault, and scoped read-only MCP knowledge server.

**Self-hosted, cloud-parity RAG ingestion gateway, document provenance vault, and read-only MCP knowledge server.**

ContextStudio bridges local object storage (**MinIO**), vector retrieval (**ChromaDB**), and AI agent tooling (**Model Context Protocol**) behind a modular **FastAPI** control/data plane and a zero-JavaScript **HTMX** dashboard. Built on Hexagonal Architecture (Ports & Adapters), it runs 100% locally via Docker Compose today while allowing any storage, vector, or embedding backend to swap cleanly for managed cloud services tomorrow.

---

## Architecture

```text
                       ┌──────────────────────────────────────────┐
                       │         ContextStudio (FastAPI)          │
                       │                                          │
  Browser (HTMX UI) ───┼──► Web Layer (/ & /partials/*)           │
  REST Clients      ───┼──► API Layer (/api/v1/*)                 │
  AI Agents (MCP)   ───┼──► Read-Only MCP Server (/mcp)           │
                       │                 │                        │
                       │         ┌───────▼───────┐                │
                       │         │ Core Services │                │
                       │         └───────┬───────┘                │
                       │    ┌────────────┼────────────┐           │
                       │    ▼            ▼            ▼           │
                       │ [BlobPort] [MetaPort]  [VectorPort]      │
                       └────┬────────────┬────────────┬───────────┘
                            │            │            │
                 ┌──────────▼──┐   ┌─────▼────┐   ┌───▼──────────┐
                 │    MinIO    │   │  SQLite  │   │   ChromaDB   │
                 │  (Local S3) │   │ (State)  │   │  (Vectors)   │
                 └─────────────┘   └──────────┘   └──────────────┘
```

---

## Key Engineering Features

* **Cloud-Parity Object Provenance (MinIO + `boto3`):** Stores original raw documents (`.pdf`, `.txt`, `.md`) in S3-compatible buckets. Every indexed vector chunk retains its exact MinIO key, allowing users and agents to trace answers back to source files and download originals.
* **Content-Addressable Deduplication:** Streams incoming uploads to compute a `SHA-256` hash paired with `tenant_id`. Prevents duplicate embedding compute when identical files are re-uploaded under new names, while permitting re-indexing when file contents change.
* **Parallel Async Ingestion Pipeline:** Isolates CPU-bound document parsing (`asyncio.to_thread`) from bounded, concurrent embedding generation (`asyncio.Semaphore` + `asyncio.gather`) to keep API and search latency low.
* **Scoped Read-Only MCP Server (`/mcp`):** Exposes strictly read-only tools (`list_collections`, `query_knowledge_base`, `recall_chat_memory`) over ASGI for LLM agents (Claude Desktop, custom agent SDKs)—enforcing least-privilege access with zero write/delete exposure.
* **Zero-JS Server-Driven Dashboard:** Built with Jinja2 templates, **HTMX**, and Tailwind CSS. Supports drag-and-drop uploads, live background ingestion polling, collection inspection, semantic search, and proxy file downloads without a Node.js build step.
* **Hexagonal Modularity (Ports & Adapters):** Core domain logic depends exclusively on Python `Protocol` interfaces—enabling zero-rewrite migration from MinIO to AWS S3, SQLite to PostgreSQL, or ChromaDB to Qdrant/`pgvector`.

---

## Quickstart (3 Steps)

### 1. Clone & Configure Environment
```bash
git clone https://github.com/your-username/ContextStudio.git
cd ContextStudio
cp .env.example .env
```

### 2. Launch the Stack
```bash
docker compose up --build -d
```

### 3. Access Services
* **ContextStudio Web Dashboard:** `http://localhost:8080`
* **Interactive REST API Docs (Swagger):** `http://localhost:8080/docs`
* **Read-Only MCP Endpoint:** `http://localhost:8080/mcp`
* **MinIO Object Storage Console:** `http://localhost:9001`

---

## Capacity Envelope & Migration Path

ContextStudio is sized for an **SMB, internal department (10–250 users), or single-user agent memory server** handling up to **~100 GB of raw documents (~1M–3M vector chunks)** on a single node:

| Layer | Local Default | Scale-Out Upgrade Path (Adapter Swap) |
| :--- | :--- | :--- |
| **Object Storage** | MinIO (`MinioBoto3Adapter`) | AWS S3 / Cloudflare R2 / GCS (env config swap) |
| **Vector Store** | ChromaDB (`ChromaHttpAdapter`) | Qdrant, Milvus, or PostgreSQL `pgvector` (DiskANN) |
| **Metadata Store** | SQLite (`SqliteAsyncAdapter`) | Managed PostgreSQL (`asyncpg`) |
| **Task Execution** | FastAPI `BackgroundTasks` | Redis + ARQ / Celery worker fleet for heavy OCR |

---

## Project Documentation

* [`AGENTS.md`](AGENTS.md) — Root steering rules and architectural guardrails for AI coding assistants.
* [`.rules/`](.rules/) — Scoped coding standards for architecture, async Python, and HTMX UI development.
* [`docs/Project_Context.md`](docs/Project_Context.md) — Architectural Decision Records (ADRs) and system invariants.
* [`docs/API_AND_MCP_SPEC.md`](docs/API_AND_MCP_SPEC.md) — Canonical database schemas, REST contracts, and MCP tool signatures.
* [`docs/ROADMAP.md`](docs/ROADMAP.md) — Phased implementation milestones and Definition of Done criteria.

---



```mermaid
flowchart LR
    subgraph Clients["Driving Clients"]
        UI["HTMX Web Dashboard<br/>(Zero-JS UI)"]
        API_Client["REST API Client<br/>(curl / SDK)"]
        Agent["AI Agent<br/>(Claude / MCP Client)"]
    end

    subgraph App["ContextStudio (FastAPI Hexagonal Core)"]
        Auth["Optional Bearer Auth<br/>& Tenant Scoping"]
        Ingest["Ingestion Service<br/>(SHA-256 Dedup + Async Batch)"]
        Retrieve["Retrieval & File Proxy<br/>(Semantic Search + Stream)"]
        MCP["Read-Only MCP Server<br/>(/mcp)"]
    end

    subgraph Infra["Local / Cloud-Parity Adapters"]
        MinIO[("MinIO (S3)<br/>Raw Document Vault")]
        SQLite[("SQLite<br/>File Metadata & State")]
        Chroma[("ChromaDB<br/>Vector Index")]
        Embed["Embedding Provider<br/>(Local / OpenAI / Ollama)"]
    end

    UI & API_Client --> Auth
    Agent --> MCP
    Auth --> Ingest & Retrieve
    MCP --> Retrieve

    Ingest -->|1. Check Hash / State| SQLite
    Ingest -->|2. Store Raw File| MinIO
    Ingest -->|3. Parallel Embed| Embed
    Ingest -->|4. Upsert Chunks| Chroma

    Retrieve -->|Query Vectors| Chroma
    Retrieve -->|Fetch Metadata| SQLite
    Retrieve -->|Stream Download| MinIO
```

## Screenshots

![File Indexing](docs/assets/File_Indexing_screen.png)


![Semantic matches](docs/assets/Semantic%20matches_screen.png)

## Connecting AI Agents via MCP (`/mcp`)

ContextStudio mounts a **read-only Model Context Protocol (MCP)** server at `/mcp` exposing three scoped tools:
* `list_knowledge_collections` — Inspect available collections and chunk counts.
* `search_knowledge_base` — Semantic search with source filename and downloadable `file_id` provenance.
* `recall_chat_memory` — Query compressed conversation summaries from the `chat_memory` collection.

### MCP Client Configuration (`claude_desktop_config.json` / Cursor)
Generate a Personal API Key (`cs_live_...`) from the ContextStudio dashboard, then configure your MCP client:

```json
{
  "mcpServers": {
    "contextstudio": {
      "url": "http://localhost:8080/mcp/",
      "headers": {
        "Authorization": "Bearer cs_live_YOUR_GENERATED_KEY"
      }
    }
  }
}
```
*(Note: When `auth.provider` is set to `"disabled"` in `config.yaml`, the `Authorization` header can be omitted).*
