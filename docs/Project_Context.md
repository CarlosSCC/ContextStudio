# Project Context & Architecture Decision Record: ContextStudio

**Project Name:** ContextStudio  
**Status:** Architecture & Design Locked (Pre-Implementation)  
**Target Scale:** Startup / Internal Enterprise / SMB (10–250 users, up to ~100 GB raw files, ~1M–3M vector chunks on a single node) & Single-User Agent Semantic Memory  

---

## 1. Executive Summary & Core Vision
ContextStudio is a self-hosted, cloud-parity RAG (Retrieval-Augmented Generation) ingestion gateway and read-only MCP (Model Context Protocol) knowledge server. It pairs **MinIO** (local S3-compatible object storage) with **ChromaDB** (vector search) behind a modular **FastAPI** control/data plane.

The system is engineered to run 100% locally via Docker Compose with zero cloud spend, while adhering to strict **Hexagonal Architecture (Ports & Adapters)** principles so every infrastructure dependency can be swapped for managed cloud services without rewriting core domain logic.

---

## 2. Locked Architectural Decisions (ADRs)

### ADR-001: Central Orchestrator & API Framework
* **Decision:** Use **FastAPI** (Python 3.11+) over Flask.
* **Rationale:** Native `asyncio` support is mandatory for parallel embedding generation (`asyncio.gather`), non-blocking communication with `chromadb.AsyncHttpClient`, automatic OpenAPI/Swagger documentation (`/docs`), and native ASGI mounting for the MCP endpoint.

### ADR-002: Local Cloud-Parity Object Storage
* **Decision:** Use **MinIO** (`minio/minio`) accessed exclusively via `boto3`.
* **Rationale:** Provides an S3-compatible local vault for raw binary documents (`.pdf`, `.txt`, etc.) with a built-in web console, enabling RAG provenance (linking vector chunks back to downloadable source files) and seamless migration to AWS S3 via environment configuration.

### ADR-003: Idempotency & Content-Based Deduplication
* **Decision:** Deduplicate uploads using **`tenant_id` (`client_id`) + SHA-256 byte hash** of the incoming file stream.
* **Rationale:** Prevents redundant embedding compute costs and duplicate vector chunks when identical files are re-uploaded under different filenames, while automatically permitting re-indexing when a file with the same name is modified.

### ADR-004: Metadata & Provenance Persistence
* **Decision:** Use **SQLite** (via async SQLAlchemy / repository pattern) for local metadata and deduplication state, upgradable to PostgreSQL.
* **Rationale:** Persists cleanly alongside `./chroma-data` with zero extra containers on day one, storing `file_id`, `tenant_id`, `filename`, `sha256_hash`, `minio_key`, `collection_name`, `upload_timestamp`, `chunk_count`, and `status` (`uploaded` -> `processing` -> `indexed` | `failed`).

### ADR-005: Read-Only Agent Access via MCP
* **Decision:** Mount a scoped, **read-only MCP server** (`FastMCP`) directly inside the FastAPI ASGI application (e.g., at `/mcp`).
* **Rationale:** Enforces least-privilege security for AI agents. Only read/query tools (`list_collections`, `query_knowledge_base`, `recall_chat_memory`) are registered; ingestion and deletion capabilities are strictly excluded from the MCP surface.

### ADR-006: Frontend Stack (Server-Driven UI)
* **Decision:** Use **Server-Side Jinja2 Templates + HTMX + Tailwind CSS (CDN)** served directly by FastAPI—no Node.js build pipeline or SPA JavaScript framework.
* **Rationale:** Eliminates frontend build complexity and state synchronization bugs while delivering reactive partial HTML updates (file uploads, live search results, collection inspection, and file downloads).

### ADR-007: Single-User Episodic Chat Memory Mode
* **Decision:** Support a dedicated `chat_memory` collection pattern for storing summarized/verified Q&A exchanges.
* **Rationale:** Reduces LLM input token usage by 80%–95% on long-running sessions by retrieving top-K relevant past context rather than replaying full chat histories. Retrieved memories must be injected at the end of prompts (immediately before the user query) to preserve LLM provider prompt-caching prefixes.

---

## 3. Software Modularity & Scalability Blueprint

To prevent vendor lock-in and allow seamless horizontal scaling beyond the single-node ceiling (~100 GB files / ~3M vector chunks), business logic must never import `chromadb`, `boto3`, or specific embedding SDKs directly.

### Core Ports (Interfaces)
1. `BlobStoragePort`: `upload(key, stream, content_type)`, `download_stream(key)`, `exists(key)` -> *Initial Adapter: `MinioBoto3Adapter`*
2. `VectorStorePort`: `upsert_chunks(collection, chunks)`, `query(collection, embedding, n_results, filters)`, `list_collections()`, `get_collection_stats(name)` -> *Initial Adapter: `ChromaHttpAdapter`*
3. `EmbedderPort`: `embed_batch(texts) -> list[list[float]]` -> *Initial Adapter: `AsyncBatchEmbedderAdapter` (supports external APIs or `asyncio.to_thread` local models)*
4. `MetadataRepositoryPort`: `find_by_hash(tenant_id, sha256)`, `create_record(...)`, `update_status(...)`, `list_files(tenant_id, collection)` -> *Initial Adapter: `SqliteAsyncAdapter`*

### Mandatory Schema Invariants (Day-One Future-Proofing)
* **Tenant Isolation (`tenant_id` / `client_id`):** Required on every MinIO object prefix (`{tenant_id}/{uuid}_{filename}`), every SQLite metadata row, and every vector metadata payload/query filter.
* **Vector Versioning (`embedding_model` & `chunk_version`):** Stored on every indexed chunk to allow zero-downtime blue/green re-indexing when upgrading embedding models.
* **Correlation IDs:** Every upload and query generates a `request_id` / `document_id` propagated across structured logs.

---

## 4. System Architecture Flow

### Write Path (Document Ingestion)
1. Client uploads file (`POST /api/upload` or HTMX form) with `tenant_id` and `collection_name`.
2. FastAPI streams bytes to compute `SHA-256` and checks `MetadataRepositoryPort` for duplicates.
3. If unique, `BlobStoragePort` persists raw file to MinIO and records `status=processing` in SQLite.
4. Background worker (`asyncio.to_thread` for CPU-bound PDF/TXT extraction & chunking) generates embeddings in parallel batches via `EmbedderPort` and upserts to ChromaDB via `VectorStorePort`.
5. Metadata status updates to `indexed` with final `chunk_count`.

### Read Path (Dashboard & MCP Agent)
* **Web Dashboard (`/`):** Renders collections, uploaded files, timestamps, metadata, search bar, and proxy download links (`/api/files/{file_id}/download` streaming from MinIO).
* **MCP Server (`/mcp`):** Exposes strictly read-only tools for LLM agents to discover collections and execute semantic searches with source provenance (`minio_key`, `filename`, `upload_timestamp`).

---

## 5. Known Ceilings & Migration Triggers

| Bottleneck | Single-Node Ceiling | Upgrade Path (Adapter Swap) |
| :--- | :--- | :--- |
| **Vector RAM Footprint** | ~2M–3M chunks (16–32 GB RAM) | Swap `ChromaHttpAdapter` for Qdrant, Milvus, or `pgvector` (DiskANN). |
| **Metadata Write Locks** | Concurrent automated workers | Swap `SqliteAsyncAdapter` for PostgreSQL (`asyncpg`). |
| **Heavy OCR / CPU Ingestion** | Multi-MB scanned PDFs at high rate | Move background task to Redis + ARQ/Celery worker container. |
| **High Availability** | Single Docker Compose host | Deploy stateless FastAPI pods behind ALB/K8s + managed AWS S3. |
