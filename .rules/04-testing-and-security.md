# Rule 04: Testing Pyramid, Auth & Input Security Guardrails

## 1. Testing Architecture (`tests/`)
Because ContextStudio follows Hexagonal Architecture, tests are strictly split into fast deterministic unit tests and containerized integration tests:


```text
tests/
├── conftest.py                # Shared fixtures & in-memory Fake Adapters
├── unit/                      # Pure core/domain tests (Zero Docker, < 1s runtime)
│   ├── test_ingestion.py      # Deduplication, chunking, state transitions
│   └── test_retrieval.py      # Tenant isolation, provenance formatting
└── integration/               # Real adapter tests against Docker Compose services
    ├── test_minio_adapter.py
    ├── test_chroma_adapter.py
    └── test_sqlite_adapter.py
```

* **Fake Adapters Over Mocks:** In `tests/conftest.py`, implement lightweight in-memory classes (`FakeBlobStorage`, `FakeVectorStore`, `FakeMetadataRepo`, `FakeEmbedder`) that satisfy the `Protocol` interfaces in `src/contextstudio/ports/`. Avoid brittle `unittest.mock.patch` calls on internal functions.
* **Mandatory Tenant Isolation Tests:** Every new retrieval or file-listing feature must include a test proving `tenant_b` cannot read, query, or download `tenant_a`'s data.

## 2. Authentication & Credential Security
* **Pluggable `AuthPort` Only:** Route handlers (`api/`, `web/`, `mcp/`) must resolve callers via `AuthPort` (`AuthenticatedUser`). Never query password hashes or parse raw cookies directly inside route functions.
* **Strong Cryptography:** Hash user passwords with Argon2/bcrypt (`pwdlib` or `bcrypt`). Hash Personal API Keys (`cs_live_...`) with `SHA-256` before storing in SQLite; display raw API keys only once upon creation.
* **Cookie Hardening:** Session cookies must set `httponly=True`, `samesite="lax"`, and `secure=settings.cookie_secure`.
* **CSRF Protection on Cookie Mutations:** Any state-changing request (`POST`, `PUT`, `DELETE`) authenticated via the `HttpOnly` session cookie must require the `HX-Request: true` header (or an explicit `X-CSRF-Token` header). Requests authenticated via `Authorization: Bearer cs_live_...` are exempt from CSRF checks.
* **Lint-Clean Credential Checks (`Ruff S105/S106`):** Never hardcode placeholder password strings or `"0.0.0.0"` defaults in `src/`. Check weak placeholders against module-level sets/constants, and keep `"tests/*" = ["S105", "S106"]` in `pyproject.toml` per-file ignores.


## 3. Input Validation & Upload Guardrails
* **Filename Path-Traversal Defense:** Never trust `UploadFile.filename` directly. Strip directory components with `Path(raw_name).name` and sanitize characters using an allowlist regex (`[^a-zA-Z0-9._-]`) before constructing `minio_key`.
* **File Size, Type Enforcement & Query Bounds:** Reject uploads exceeding `settings.max_upload_mb` (`HTTP 413`). Enforce pagination limits (`limit <= 200`) on `GET /api/files` and `n_results <= 25` on vector searches and validate MIME/extensions (`.pdf`, `.txt`, `.md`) before streaming to MinIO.
* **No Secrets in Code or Logs:** Passwords, `session_secret_key`, and raw API keys must never appear in structured logs, error tracebacks, or HTML templates. Credentials (`MINIO_ROOT_PASSWORD`, `EMBEDDING_API_KEY`) must load exclusively via `pydantic-settings`

