# Rule 02: Python 3.11+ & Async Execution Standards

## 1. Event Loop Protection (Non-Negotiable)
FastAPI runs on a single-threaded `asyncio` event loop. Blocking it degrades search and UI responsiveness for all users.
* **CPU-Bound Work:** PDF text extraction (`pypdf`), text chunking, and local embedding inference must be offloaded via `await asyncio.to_thread(...)`.
* **Synchronous SDKs:** `boto3` is synchronous. All `boto3` calls inside `MinioBoto3Adapter` must be wrapped in `await asyncio.to_thread(...)`.
* **Native Async I/O:** Use `chromadb.AsyncHttpClient`, `aiosqlite` (or `sqlalchemy.ext.asyncio`), and `httpx.AsyncClient` for network and database operations.

## 2. Parallelism & Backpressure
* **Bounded Concurrency:** When embedding document chunks in parallel, never fire unbounded `asyncio.gather()` calls that trigger rate limits or OOM errors. Always guard external or local batch calls with `asyncio.Semaphore(settings.max_embed_concurrency)`.
* **Streaming Hashing:** Compute `SHA-256` hashes by reading uploaded file streams in chunks (e.g., `64 KB` blocks) rather than loading multi-megabyte files blindly into memory twice.

## 3. Typing, Configuration & Error Handling
* **Strict Type Hints:** All function signatures (parameters and return types) must have complete PEP 484 type annotations (`list[str]`, `dict[str, Any]`, `str | None`).
* **12-Factor Config:** Never call `os.getenv()` directly in application modules. Access all configuration through the singleton `Settings` class (`pydantic-settings`) in `src/contextstudio/config.py`.
* **Domain Exceptions:** Adapters must catch vendor-specific exceptions (e.g., `botocore.exceptions.ClientError`, `chromadb.errors.ChromaError`) and translate them into clean domain exceptions defined in `domain/exceptions.py` (`StorageError`, `VectorStoreError`, `DuplicateFileError`, `FileNotFoundError`).

## 4. Observability & Structured Logging
* Use standard `logging` configured for structured output.
* Generate a `request_id` (UUID4) at the HTTP/MCP boundary and propagate `request_id`, `tenant_id`, and `file_id` across all log messages in the ingestion and retrieval pipelines.
* Never log raw document contents, API keys, or MinIO credentials.
