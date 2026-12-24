# ContextStudio — API, Data Schema & MCP Specification

**Version:** 1.0  
**Scope:** Canonical data contracts for SQLite metadata, Vector payloads, REST endpoints, HTMX partial routes, and Read-Only MCP tools.

---

## 1. Metadata Persistence Schema (SQLite)

Table: `files`

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `file_id` | `TEXT` | `PRIMARY KEY` | UUIDv4 generated upon upload |
| `tenant_id` | `TEXT` | `NOT NULL, INDEX` | Organization, workspace, or user identifier |
| `filename` | `TEXT` | `NOT NULL` | Sanitized original filename (e.g., `architecture.pdf`) |
| `content_type` | `TEXT` | `NOT NULL` | MIME type (`application/pdf`, `text/plain`, `text/markdown`) |
| `file_size_bytes` | `INTEGER` | `NOT NULL` | Raw size in bytes |
| `sha256_hash` | `TEXT` | `NOT NULL` | Hex-encoded SHA-256 digest of file content |
| `minio_key` | `TEXT` | `NOT NULL, UNIQUE` | Object storage path: `{tenant_id}/{file_id}/{filename}` |
| `collection_name` | `TEXT` | `NOT NULL, INDEX` | Target vector collection name |
| `status` | `TEXT` | `NOT NULL` | Enum: `processing` \| `indexed` \| `failed` |
| `chunk_count` | `INTEGER` | `DEFAULT 0` | Total chunks indexed into vector store |
| `embedding_model` | `TEXT` | `NOT NULL` | Model identifier used to generate embeddings |
| `error_message` | `TEXT` | `NULLABLE` | Failure reason if `status == 'failed'` |
| `created_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC timestamp (`2026-12-23T18:00:00Z`) |

**Composite Unique Constraint:**  
`UNIQUE(tenant_id, collection_name, sha256_hash)` — Enforces idempotency per tenant and collection while allowing identical files across isolated tenants or collections.

---

## 2. Vector Chunk Payload Contract

Every vector upserted into `VectorStorePort` must adhere to this metadata structure:

```json
{
  "id": "{file_id}_chunk_{chunk_index}",
  "document": "Extracted chunk text...",
  "metadata": {
    "tenant_id": "acme-corp",
    "file_id": "550e8400-e29b-41d4-a716-446655440000",
    "source_filename": "architecture.pdf",
    "minio_key": "acme-corp/550e8400-e29b-41d4-a716-446655440000/architecture.pdf",
    "chunk_index": 0,
    "upload_timestamp": "2026-12-23T18:00:00Z",
    "embedding_model": "text-embedding-3-small",
    "chunk_version": "v1"
  }
}
```

---

## 3. REST JSON API Endpoints (`/api`)

### 3.1 Health Check
* **`GET /health`**
* **Response (`200 OK`):**
  ```json
  {
    "status": "healthy",
    "services": {
      "sqlite": "ok",
      "minio": "ok",
      "vector_store": "ok"
    }
  }
  ```

### 3.2 Upload & Ingest File
* **`POST /api/upload`** (`multipart/form-data`)
* **Form Fields:**
  * `file`: Binary file (`.pdf`, `.txt`, `.md`)
  * `tenant_id`: `str` (default: `"default"`)
  * `collection_name`: `str` (default: `"general"`)
* **Response (`202 Accepted` — New File):**
  ```json
  {
    "status": "processing",
    "duplicate": false,
    "file": {
      "file_id": "550e8400-e29b-41d4-a716-446655440000",
      "filename": "architecture.pdf",
      "collection_name": "general",
      "created_at": "2026-12-23T18:00:00Z"
    }
  }
  ```
* **Response (`200 OK` — Duplicate Detected):**
  ```json
  {
    "status": "skipped",
    "duplicate": true,
    "message": "File already indexed in this collection.",
    "file": { "file_id": "...", "filename": "architecture.pdf", "status": "indexed" }
  }
  ```

### 3.3 List Files
* **`GET /api/files?tenant_id={tenant_id}&collection_name={optional}`**
* **Response (`200 OK`):** Returns JSON array of file metadata records ordered by `created_at DESC`.

### 3.4 Download Original File (MinIO Proxy Stream)
* **`GET /api/files/{file_id}/download?tenant_id={tenant_id}`**
* **Response (`200 OK`):** Streams raw binary file from MinIO with `Content-Disposition: attachment; filename="{filename}"`. Returns `404` if `file_id` does not belong to `tenant_id`.

### 3.5 List Collections
* **`GET /api/collections?tenant_id={tenant_id}`**
* **Response (`200 OK`):**
  ```json
  {
    "collections": [
      { "name": "general", "chunk_count": 142, "metadata": {} }
    ]
  }
  ```

### 3.6 Semantic Search Query
* **`POST /api/query`**
* **Request Body:**
  ```json
  {
    "tenant_id": "default",
    "collection_name": "general",
    "query": "How does deduplication work?",
    "n_results": 5
  }
  ```
* **Response (`200 OK`):**
  ```json
  {
    "query": "How does deduplication work?",
    "matches": [
      {
        "chunk_id": "550e8400..._chunk_2",
        "text": "Uploads are hashed using SHA-256...",
        "score": 0.89,
        "source_filename": "architecture.pdf",
        "file_id": "550e8400-e29b-41d4-a716-446655440000",
        "download_url": "/api/files/550e8400-e29b-41d4-a716-446655440000/download?tenant_id=default"
      }
    ]
  }
  ```

---

## 4. Read-Only MCP Server Specification (`/mcp`)

Mounted via `FastMCP` on FastAPI ASGI app. **Write/delete tools are strictly forbidden.**

### Tool 1: `list_knowledge_collections`
* **Signature:** `async def list_knowledge_collections(tenant_id: str = "default") -> list[dict[str, Any]]`
* **Docstring:** *"List all available knowledge base collections and their document chunk counts for a given tenant."*

### Tool 2: `search_knowledge_base`
* **Signature:** `async def search_knowledge_base(query: str, collection_name: str = "general", tenant_id: str = "default", top_k: int = 5) -> list[dict[str, Any]]`
* **Docstring:** *"Search indexed documents using semantic similarity. Returns the most relevant text excerpts along with source filename, upload timestamp, and file_id provenance."*

### Tool 3: `recall_chat_memory`
* **Signature:** `async def recall_chat_memory(topic_query: str, tenant_id: str = "default", top_k: int = 3) -> list[dict[str, Any]]`
* **Docstring:** *"Retrieve relevant past conversation summaries from the 'chat_memory' collection to maintain long-term context without loading full chat logs."*