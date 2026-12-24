# Rule 03: Server-Driven UI (Jinja2 + HTMX + Tailwind CSS)

## 1. Zero-JavaScript Build Pipeline
* Do **not** introduce Node.js, `npm`, React, Vue, Vite, or standalone `.js` bundler files.
* Load **HTMX** and **Tailwind CSS** via pinned CDN `<script>` tags inside `templates/base.html`.
* All interactivity (file uploads, collection filtering, semantic search, status polling, error banners) must be driven by declarative HTML `hx-*` attributes and server-rendered HTML fragments.

## 2. Template Organization
```text
templates/
├── base.html                  # Base HTML shell, Tailwind & HTMX CDN imports, layout nav
├── index.html                 # Main dashboard view extending base.html
└── partials/                  # Reusable HTML fragments returned to HTMX swaps
    ├── upload_result.html     # Success, duplicate-skipped, or validation alert banner
    ├── files_table.html       # Table rows of uploaded files, dates, status, download links
    ├── file_row.html          # Single table row (used for live status polling)
    ├── collections_list.html  # Cards/list of vector collections & chunk counts
    └── search_results.html    # Ranked semantic search chunks with source provenance links
```

## 3. Dual-Mode Route Pattern (`HX-Request`)
Web routes in `src/contextstudio/web/routes.py` must inspect the `HX-Request` header (`request.headers.get("hx-request") == "true"`):
* **If `HX-Request` is true:** Return only the targeted partial template (`TemplateResponse("partials/...", ...)`).
* **If `HX-Request` is absent (full page load / browser refresh):** Render the full `index.html` page with complete context so URLs remain bookmarkable and resilient.

## 4. Live Ingestion Polling Pattern
When a file is uploaded, it transitions asynchronously from `processing` to `indexed` (or `failed`):
* While `file.status == "processing"`, `partials/file_row.html` must render a pulsing status badge with `hx-get="/web/files/{{ file.file_id }}/row"`, `hx-trigger="every 2s"`, and `hx-swap="outerHTML"`.
* Once `file.status` becomes `"indexed"` or `"failed"`, omit the `hx-trigger` attribute so polling stops automatically without client-side scripts.

## 5. File Downloads
Download links in `partials/files_table.html` must point to the FastAPI proxy stream route (`/api/files/{{ file.file_id }}/download?tenant_id={{ file.tenant_id }}`) with standard `<a href="..." download>` tags—never expose internal Docker hostnames (`minio:9000`) to the browser.
