# Milestone 4 — Server-Driven Web Dashboard (Jinja2 + HTMX) — Implementation Plan

**Status:** Draft for review (no code written yet)
**Branch:** `feat/milestone4_web_frontend_claudeOpus48High`
**Goal (from ROADMAP.md):** Deliver a zero-JS-build web interface at `http://localhost:8080/` for login,
document management, search, and admin user/API-key creation.

This plan is self-contained so it can be executed step-by-step (goal-based) later.

---

## 0. Confirmed design decisions

| # | Decision | Choice |
|---|----------|--------|
| 1 | **Route namespace** | Honor each doc's literal strings: `/login` + `/logout`; status poll at `/web/files/{file_id}/row`; file delete via `/api/files/{id}`; downloads via `/api/files/{id}/download`; all other HTMX fragment routes under `/partials/*`. |
| 2 | **Mutation targets** | File **delete** uses the JSON `DELETE /api/files/{id}` (roadmap literal). All other mutations (upload, search, create-user, api-key create/revoke) use dedicated **web routes returning HTML partials**. |
| 3 | **M4 scope** | File upload + search + collections + admin (users / API keys) **only**. No text-ingest / chat_memory UI in M4. |
| 4 | **Settings partial** | Single `settings_modal.html` container, with small server-rendered sub-fragments (created-key reveal + refreshed lists) swapped into it. |
| 5 | **CSS delivery** | Pinned **Tailwind Play CDN** `<script>`; **HTMX** from its pinned CDN `<script>`. No npm/build, no custom business-logic JS. |

---

## 1. Architecture & invariants to respect

- **Hexagonal boundary:** `web/` is a *driving adapter*. It MAY import FastAPI and `core/` services; it
  consumes `IngestionService`, `RetrievalService`, and `AuthPort` via `app.state` (same pattern as `api/`).
  It MUST NOT import `adapters/` or vendor SDKs. (import-linter: `api | web | mcp` is the top layer.)
- **Dual-mode rendering (rule 03 §3):** every page-capable route inspects `request.headers.get("hx-request") == "true"`.
  HX request → return the targeted partial; full load/refresh → render `index.html` with full context.
- **CSRF is already enforced** in `api/routes.get_current_user`: cookie-authed state-changing requests require
  `HX-Request: true` (HTMX sends this automatically) or `X-CSRF-Token`. No extra client JS needed.
- **Multi-tenancy:** `tenant_id` is always derived from the authenticated user (never from the client). Web
  routes resolve the user via `AuthPort` and pass the `AuthenticatedUser` into core services exactly like the API.
- **Auth modes:** `disabled` → no login page; `/` renders directly as the default admin. `local`/`oidc` →
  unauthenticated `/` redirects to `/login`.
- **Security:** Jinja2 autoescaping stays on (XSS defense for filenames, search text, error messages). Raw
  API keys are shown exactly once on creation and never logged or re-rendered. No secrets in templates.

---

## 2. New / changed files

### Source
```
src/contextstudio/web/deps.py        # Jinja2Templates factory + template-dir resolution + auth/service accessors
src/contextstudio/web/routes.py      # web_router: pages + /partials/* fragment routes + /login,/logout
src/contextstudio/main.py            # (edit) include web_router
Dockerfile                           # (edit) COPY templates ./templates
```

### Templates (repo-root `templates/`, per rule 03 §2)
```
templates/base.html
templates/login.html
templates/index.html
templates/partials/upload_result.html
templates/partials/files_table.html
templates/partials/file_row.html
templates/partials/collections_list.html
templates/partials/search_results.html
templates/partials/settings_modal.html
templates/partials/_api_key_created.html   # sub-fragment: one-time raw-key reveal (included by settings_modal)
```

### Tests
```
tests/conftest.py                    # (edit) extend fake auth into a full FakeAuthPort (all AuthPort methods)
tests/unit/test_web_auth.py          # login/logout, unauth redirect, disabled-mode direct render
tests/unit/test_web_dashboard.py     # dual-mode render, upload banner, files table, poll-row stop condition
tests/unit/test_web_admin.py         # create-user, api-key create (one-time reveal) + revoke, cross-tenant isolation
```

---

## 3. Template-directory resolution (Docker-safe)

The package is installed into `.venv/site-packages` in the image, so `__file__`-relative paths to repo-root
`templates/` break in Docker. Resolution strategy:

1. Honor `CONTEXTSTUDIO_TEMPLATES_DIR` env override if set.
2. Else try `Path.cwd() / "templates"` (Docker `WORKDIR=/app` + `COPY templates ./templates`; dev run from repo root).
3. Else fall back to a repo-root guess relative to this file (dev editable installs).

Add `COPY templates ./templates` to the Dockerfile before the final stage.

---

## 4. Routes (contract)

All routes resolve the user via `AuthPort.resolve_user(bearer, cookie)`; on `AuthenticationError`, page routes
redirect to `/login` (303 or `HX-Redirect`), fragment routes return a 401-ish inline banner / `HX-Redirect`.

| Method | Path | Returns | Notes |
|--------|------|---------|-------|
| GET | `/` | `index.html` (full) | Redirects to `/login` when unauth & provider≠disabled. |
| GET | `/login` | `login.html` | Only when provider≠disabled; redirects to `/` if already authed. |
| POST | `/login` | `HX-Redirect: /` or error partial | Uses `AuthPort.authenticate_password` + `create_session_token`; sets hardened `cs_session` cookie (httponly, samesite=lax, secure=cfg.app.cookie_secure). |
| POST | `/logout` | `HX-Redirect: /login` | Clears cookie. |
| POST | `/partials/upload` | `upload_result.html` | multipart; calls `IngestionService.prepare_file_upload` + `BackgroundTasks.process_uploaded_file`. Response = banner (success/duplicate/validation) **plus** an `hx-swap-oob` new `file_row` prepended to the table so it begins self-polling. |
| GET | `/partials/files` | `files_table.html` | Supports `collection_name`, `limit`, `offset` (bounds enforced). Used on load + after actions. |
| GET | `/web/files/{file_id}/row` | `file_row.html` | Single-row poll endpoint (rule 03 literal). |
| GET | `/partials/collections` | `collections_list.html` | Tenant-scoped collection cards + chunk counts; feeds the search collection selector. |
| POST | `/partials/search` | `search_results.html` | `RetrievalService.search` (n_results ≤ 25); results link to `/api/files/{id}/download`. |
| GET | `/partials/settings` | `settings_modal.html` | Admin: users list + create form; everyone: API-keys list + create form. |
| POST | `/partials/users` | refreshed users fragment | Admin-only (`require_admin` equivalent); `AuthPort.create_user`. |
| POST | `/partials/api-keys` | `_api_key_created.html` + OOB refreshed list | Shows raw `cs_live_...` once; never stored/rendered again. |
| DELETE | `/partials/api-keys/{key_id}` | refreshed keys list | `AuthPort.revoke_api_key`. |
| DELETE | `/api/files/{id}` | *(existing API, 204)* | UI uses `hx-delete` + `hx-target="closest tr"` `hx-swap="outerHTML"` → empty body removes the row. |

---

## 5. Key HTMX behaviors (zero custom JS)

- **Live status polling (rule 03 §4):** in `file_row.html`, when `status == "processing"` render
  `hx-get="/web/files/{{ file.file_id }}/row" hx-trigger="every 2s" hx-swap="outerHTML"` with a pulsing badge.
  When `indexed`/`failed`, omit `hx-trigger` so polling stops automatically.
- **Upload:** form `hx-post="/partials/upload" hx-encoding="multipart/form-data" hx-target="#upload-result"`;
  response banner + OOB new row. Client-visible size/type errors come back as a server-rendered banner (413/415 mapped).
- **Delete:** button `hx-delete="/api/files/{id}" hx-target="closest tr" hx-swap="outerHTML" hx-confirm="Delete this file?"`.
- **Search:** form `hx-post="/partials/search" hx-target="#search-results"`.
- **Download:** `<a href="/api/files/{{ file.file_id }}/download" download>` (never exposes `minio:9000`).
- **Settings:** opened via `hx-get="/partials/settings"` into a modal container; forms post and swap sub-fragments.

---

## 6. Testing strategy (`make check` must stay green)

- **Extend `conftest.py`:** replace/augment `FakeAuthProvider` with a `FakeAuthPort` implementing the full
  `AuthPort` surface (`bootstrap`, `resolve_user`, `authenticate_password`, `create_session_token`,
  `create_user`, `list_users`, `issue_api_key`, `list_api_keys`, `revoke_api_key`) so `create_app`'s lifespan
  (`bootstrap`, `recover_stuck_jobs`, `ensure_bucket`) runs under `TestClient`.
- **Web tests** build the app via `create_app(..., auth_port=..., storage=fake, ...)` and use `fastapi.testclient.TestClient`:
  - unauthenticated `/` → redirect to `/login` (local mode); `disabled` mode renders dashboard directly.
  - login success sets cookie + `HX-Redirect`; bad credentials → error partial, no cookie.
  - dual-mode: `HX-Request: true` returns a partial; plain GET returns full `index.html`.
  - upload → `upload_result` banner + processing row; poll row endpoint returns row and stops polling once not processing.
  - admin create-user; api-key create reveals raw key once; revoke removes it.
  - **cross-tenant isolation:** tenant B cannot list/see/delete tenant A's files via web routes (mirrors rule 04 §1).
- **Quality gates:** `ruff check` + `ruff format --check` (src/tests), `mypy src` (strict — full annotations,
  typed `Response`/`HTMLResponse`), `lint-imports` (web imports only core/ports/domain + FastAPI), `pytest tests/unit`.
- No new runtime dependencies required (`jinja2`, `python-multipart` already present).

---

## 7. Execution phases (checkpoints for goal-based run)

1. **Scaffold:** `web/deps.py` (templates + accessors), `base.html`, Dockerfile `COPY templates`, mount `web_router` in `main.py`, stub `/` route. → app boots, `/` renders.
2. **Auth UI:** `login.html`, `/login`,`/logout`, unauth redirect + disabled-mode bypass. → login flow works.
3. **Dashboard read views:** `index.html`, `files_table.html`, `file_row.html`, `collections_list.html`, `/partials/files`, `/web/files/{id}/row`, `/partials/collections`. → listing + live polling work.
4. **Upload + search:** `/partials/upload`, `upload_result.html`, `/partials/search`, `search_results.html`; delete wiring. → full doc lifecycle in UI.
5. **Admin settings:** `settings_modal.html`, `_api_key_created.html`, `/partials/settings`, `/partials/users`, `/partials/api-keys` (create + revoke). → admin flows work.
6. **Tests + gate:** extend conftest, add web tests, run `make check` to green; manual smoke via `make up`.

---

## 8. Definition of Done (from ROADMAP.md)

- [ ] `http://localhost:8080/` redirects unauthenticated users to `/login` under `local` auth, and renders the full workspace after login.
- [ ] Uploading, polling status, downloading, deleting files, and generating MCP API keys work with zero custom JavaScript.
- [ ] `make check` exits with code `0`.

---

## 9. Open risks / notes

- **Tailwind Play CDN** is a JS utility CDN (allowed: no build, no business-logic JS). If a stricter "no JS at all for CSS" stance is later required, swap to a pinned prebuilt Tailwind stylesheet URL (one-line change in `base.html`).
- Download link may include a harmless `?tenant_id=` per rule 03 §5 wording; the API ignores it and resolves tenant from the user. Will omit it to avoid implying client-supplied tenancy.
- `web_router` is mounted without a prefix; routes are chosen to avoid collisions with `/api/*` and `/health`.
