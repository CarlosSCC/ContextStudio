# ContextStudio — Configuration, Data Schema, API & MCP Specification

**Version:** 1.1
**Scope:** Canonical data contracts for `config.yaml`, SQLite metadata & tables, Vector payloads, REST endpoints, HTMX partial routes, and Read-Only MCP tools.

---

## 1. YAML Configuration Contract (`config.yaml`)

Mounted at `/app/config.yaml` (override path via `CONTEXTSTUDIO_CONFIG_PATH`). Environment variables override YAML keys via `pydantic-settings`.

```yaml
app:
  host: "0.0.0.0"
  port: 8080
  max_upload_mb: 50
  session_secret_key: "change-me-in-production"

auth:
  provider: "local" # Options: "disabled" | "local" | "oidc"
  local:
    bootstrap_admin_username: "admin"
    bootstrap_admin_password: "change-me-now"
    default_tenant_id: "default"
    session_ttl_hours: 24
  oidc:
    issuer_url: ""
    client_id: ""
    client_secret: ""

database:
  sqlite_path: "/app/data/contextstudio.db"

storage:
  endpoint_url: "http://minio:9000"
  access_key: "minioadmin"
  secret_key: "minioadmin"
  bucket_name: "contextstudio-vault"

vector_store:
  host: "chromadb"
  port: 8000

embeddings:
  provider: "local" # Options: "local" | "openai_compatible"
  model_name: "all-MiniLM-L6-v2"
  dimensions: 384
  api_base_url: ""
  api_key: ""
```

---


## 2. Metadata Persistence Schema (SQLite)
### Table 1: `users`

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `user_id` | `TEXT` | `PRIMARY KEY` | UUIDv4 |
| `username` | `TEXT` | `NOT NULL, UNIQUE` | Login handle |
| `password_hash` | `TEXT` | `NOT NULL` | Argon2 / bcrypt password hash |
| `tenant_id` | `TEXT` | `NOT NULL, INDEX` | Workspace/tenant isolation key |
| `role` | `TEXT` | `NOT NULL` | Enum: `admin` \| `member` |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1` | `1` = active, `0` = disabled |
| `created_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC timestamp |

### Table 2: `api_keys`

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `key_id` | `TEXT` | `PRIMARY KEY` | UUIDv4 |
| `user_id` | `TEXT` | `NOT NULL, FK(users)` | Owner user ID |
| `name` | `TEXT` | `NOT NULL` | Human label (e.g., `"Claude Desktop MCP"`) |
| `key_prefix` | `TEXT` | `NOT NULL` | First 12 chars for UI display (`cs_live_a1b2...`) |
| `key_hash` | `TEXT` | `NOT NULL, UNIQUE` | SHA-256 hash of full API key |
| `created_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC timestamp |
| `last_used_at` | `TEXT` | `NULLABLE` | Last authenticated request timestamp |

### Table 3: `files`

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `file_id` | `TEXT` | `PRIMARY KEY` | UUIDv4 generated upon upload |
| `tenant_id` | `TEXT` | `NOT NULL, INDEX` | Derived from authenticated `User.tenant_id` |
| `uploaded_by` | `TEXT` | `NOT NULL` | `User.username` who uploaded the file |
| `filename` | `TEXT` | `NOT NULL` | Sanitized original filename |
| `content_type` | `TEXT` | `NOT NULL` | MIME type (`application/pdf`, `text/plain`, `text/markdown`) |
| `file_size_bytes` | `INTEGER` | `NOT NULL` | Raw size in bytes |
| `sha256_hash` | `TEXT` | `NOT NULL` | Hex-encoded SHA-256 digest of file content |
| `minio_key` | `TEXT` | `NOT NULL, UNIQUE` | Object path: `{tenant_id}/{file_id}/{filename}` |
| `collection_name` | `TEXT` | `NOT NULL, INDEX` | Target vector collection name |
| `status` | `TEXT` | `NOT NULL` | Enum: `processing` \| `indexed` \| `failed` |
| `chunk_count` | `INTEGER` | `DEFAULT 0` | Total chunks indexed into vector store |
| `embedding_model` | `TEXT` | `NOT NULL` | Model identifier used to generate embeddings |
| `error_message` | `TEXT` | `NULLABLE` | Failure reason if `status == 'failed'` |
| `created_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC timestamp |

**Composite Unique Constraint on `files`:**  
`UNIQUE(tenant_id, collection_name, sha256_hash)` — Enforces deduplication per tenant and collection. If an existing row has `status == 'failed'`, re-uploading resets it to `processing` and retries ingestion.

---

## 3. Vector Chunk Payload Contract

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

Physical Collection Isolation: ChromaHttpAdapter internally maps every user-facing collection_name to f"{tenant_id}__{collection_name}" inside ChromaDB while returning the clean collection_name in all API, UI, and MCP responses. This prevents cross-tenant name and embedding-dimension collisions.


---

## 4. REST JSON API Endpoints (`/api`)

All `/api/*` endpoints (except `/api/auth/login`) require either a valid `HttpOnly` session cookie or `Authorization: Bearer cs_live_...` header (unless `auth.provider == "disabled"`). `tenant_id` is always resolved from the authenticated user.

### 4.1 Health Check (Unauthenticated)
* **`GET /health`** -> `200 OK` (`{"status": "healthy", "services": {"sqlite": "ok", "minio": "ok", "vector_store": "ok"}}`)

### 4.2 Authentication & User Management
* **`POST /api/auth/login`**: Body `{"username": "...", "password": "..."}` -> Sets `HttpOnly` session cookie, returns `200 OK` with user profile.
* **`POST /api/auth/logout`**: Clears session cookie -> `200 OK`.
* **`GET /api/users`** *(Admin role required)*: Lists users within the admin's `tenant_id`.
* **`POST /api/users`** *(Admin role required)*: Body `{"username": "...", "password": "...", "role": "member"}` -> Creates sub-user in the same `tenant_id` (`201 Created`).
* **`POST /api/api-keys`**: Body `{"name": "Claude MCP"}` -> Returns `{"key_id": "...", "raw_key": "cs_live_..."}` **once**.
* **`DELETE /api/api-keys/{key_id}`**: Revokes key owned by the current user (`204 No Content`).
* **`GET /api/auth/me`**: Returns the currently authenticated user's profile (`200 OK`).
* **`GET /api/api-keys`**: Lists Personal API Keys owned by the current user (`200 OK`, prefixes only—never raw keys).


### 4.3 Upload & Ingest File
* **`POST /api/upload`** (`multipart/form-data`: `file`, `collection_name="general"`)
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

### 4.3b Direct Text Ingestion (Chat Memory & Snippets)
* **`POST /api/ingest/text`** (`application/json`)
* **Request Body:**
  ```json
  {
    "collection_name": "chat_memory",
    "text": "User decided to use Hexagonal Architecture with SQLite and MinIO.",
    "source_label": "session-2026-12-25"
  }
  ```
* **Behavior:** Hashes `text` with SHA-256 for deduplication, skips MinIO object upload (setting `minio_key` to `inline://{file_id}`), and indexes chunks directly into `VectorStorePort`.
* **Response:** `202 Accepted` (`{"status": "processing", "duplicate": false, "file_id": "..."}`) or `200 OK` (`{"status": "skipped", "duplicate": true}`).


### 4.4 List Files (Paginated)
* **`GET /api/files?collection_name={optional}&limit=50&offset=0`**
* **Constraints:** `limit` default `50`, min `1`, max `200`; `offset` default `0`, min `0`.
* **Response (`200 OK`):**
  ```json
  {
    "items": [ { "file_id": "...", "filename": "...", "status": "indexed", "created_at": "..." } ],
    "total": 124,
    "limit": 50,
    "offset": 0
  }
  ```

### 4.5 Download Original File (MinIO Proxy Stream)
* **`GET /api/files/{file_id}/download`**
* **Response (`200 OK`):** Streams raw binary file from MinIO with `Content-Disposition: attachment; filename="{filename}"`. Returns `404` if `file_id` does not belong to the authenticated user's `tenant_id`.

### 4.6 Delete File & Associated Vectors
* **`DELETE /api/files/{file_id}`**
* **Behavior:** Verifies `file_id` belongs to `User.tenant_id`, deletes all chunks matching `file_id` from `VectorStorePort`, deletes `minio_key` from `BlobStoragePort`, and removes the row from SQLite.
* **Response:** `204 No Content` (or `404 Not Found`).

### 4.7 List Collections & Semantic Search
* **`GET /api/collections`** -> Lists collections and chunk counts scoped to `User.tenant_id`.
* **`POST /api/query`**: Body `{"collection_name": "general", "query": "...", "n_results": 5}` (`1 <= n_results <= 25`) -> Returns top matches with `download_url` provenance.

### 4.8 Standard Error Envelope
All `4xx`/`5xx` JSON responses follow:
```json
{
  "detail": "Human-readable error description",
  "code": "UNAUTHORIZED | FORBIDDEN | NOT_FOUND | DUPLICATE_FILE | DIMENSION_MISMATCH | PAYLOAD_TOO_LARGE"
}

## 5. Read-Only MCP Server Specification (`/mcp`)

Mounted via `FastMCP` at `/mcp`. Authenticates via `Authorization: Bearer cs_live_...` (resolving `tenant_id` from the API key owner, or `"default"` when `auth.provider == "disabled"`). **Write and delete tools are strictly forbidden.**

### Tool 1: `list_knowledge_collections`
* **Signature:** `async def list_knowledge_collections(tenant_id: str = "default") -> list[dict[str, Any]]`
* **Docstring:** *"List all available knowledge base collections and their document chunk counts for a given tenant. Lists collections and chunk counts for the authenticated tenant."*

### Tool 2: `search_knowledge_base`
* **Signature:** `async def search_knowledge_base(query: str, collection_name: str = "general", tenant_id: str = "default", top_k: int = 5) -> list[dict[str, Any]]`
* **Docstring:** *"Search indexed documents using semantic similarity. Returns the most relevant text excerpts along with source filename, upload timestamp, and file_id provenance."*

### Tool 3: `recall_chat_memory`
* **Signature:** `async def recall_chat_memory(topic_query: str, tenant_id: str = "default", top_k: int = 3) -> list[dict[str, Any]]`
* **Docstring:** *"Retrieve relevant past conversation summaries from the 'chat_memory' collection to maintain long-term context without loading full chat logs.  Searches the tenant's `chat_memory` collection for compressed historical context."*