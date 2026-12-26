from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from contextstudio.domain.models import ApiKeyRecord, FileRecord, FileStatus, UserRecord, UserRole

_CREATE_FILES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS files (
    file_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    uploaded_by TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL,
    sha256_hash TEXT NOT NULL,
    minio_key TEXT NOT NULL UNIQUE,
    collection_name TEXT NOT NULL,
    status TEXT NOT NULL,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    embedding_model TEXT NOT NULL,
    error_message TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, collection_name, sha256_hash)
);
"""

_CREATE_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_files_tenant_created ON files (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_files_tenant_collection ON files (tenant_id, collection_name);
"""

_CREATE_USERS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
"""

_CREATE_API_KEYS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS api_keys (
    key_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
"""


def _row_to_file_record(row: aiosqlite.Row) -> FileRecord:
    status_val = str(row["status"])
    valid_status: FileStatus = (
        status_val if status_val in {"processing", "indexed", "failed"} else "failed"  # type: ignore[assignment]
    )
    return FileRecord(
        file_id=str(row["file_id"]),
        tenant_id=str(row["tenant_id"]),
        uploaded_by=str(row["uploaded_by"]),
        filename=str(row["filename"]),
        content_type=str(row["content_type"]),
        file_size_bytes=int(row["file_size_bytes"]),
        sha256_hash=str(row["sha256_hash"]),
        minio_key=str(row["minio_key"]),
        collection_name=str(row["collection_name"]),
        status=valid_status,
        chunk_count=int(row["chunk_count"]),
        embedding_model=str(row["embedding_model"]),
        error_message=str(row["error_message"]) if row["error_message"] is not None else None,
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


class SqliteAsyncAdapter:
    """Async SQLite repository managing file ingestion metadata and deduplication."""

    def __init__(self, sqlite_path: str) -> None:
        self._db_path = Path(sqlite_path)

    async def initialize(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute(_CREATE_FILES_TABLE_SQL)
            await db.executescript(_CREATE_INDEXES_SQL)
            await db.executescript(_CREATE_USERS_TABLE_SQL)
            await db.executescript(_CREATE_API_KEYS_TABLE_SQL)
            await db.commit()

    async def get_file_by_hash(
        self, tenant_id: str, collection_name: str, sha256_hash: str
    ) -> FileRecord | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT * FROM files
                WHERE tenant_id = ? AND collection_name = ? AND sha256_hash = ?
                """,
                (tenant_id, collection_name, sha256_hash),
            )
            row = await cursor.fetchone()
            return _row_to_file_record(row) if row is not None else None

    async def get_file_by_id(self, tenant_id: str, file_id: str) -> FileRecord | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM files WHERE tenant_id = ? AND file_id = ?",
                (tenant_id, file_id),
            )
            row = await cursor.fetchone()
            return _row_to_file_record(row) if row is not None else None

    async def upsert_file(self, record: FileRecord) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO files (
                    file_id, tenant_id, uploaded_by, filename, content_type,
                    file_size_bytes, sha256_hash, minio_key, collection_name,
                    status, chunk_count, embedding_model, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, collection_name, sha256_hash) DO UPDATE SET
                    file_id = excluded.file_id,
                    uploaded_by = excluded.uploaded_by,
                    filename = excluded.filename,
                    content_type = excluded.content_type,
                    file_size_bytes = excluded.file_size_bytes,
                    minio_key = excluded.minio_key,
                    status = excluded.status,
                    chunk_count = excluded.chunk_count,
                    embedding_model = excluded.embedding_model,
                    error_message = excluded.error_message,
                    created_at = excluded.created_at
                """,
                (
                    record.file_id,
                    record.tenant_id,
                    record.uploaded_by,
                    record.filename,
                    record.content_type,
                    record.file_size_bytes,
                    record.sha256_hash,
                    record.minio_key,
                    record.collection_name,
                    record.status,
                    record.chunk_count,
                    record.embedding_model,
                    record.error_message,
                    record.created_at.isoformat(),
                ),
            )
            await db.commit()

    async def update_file_status(
        self,
        tenant_id: str,
        file_id: str,
        status: FileStatus,
        chunk_count: int = 0,
        error_message: str | None = None,
    ) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                UPDATE files
                SET status = ?, chunk_count = ?, error_message = ?
                WHERE tenant_id = ? AND file_id = ?
                """,
                (status, chunk_count, error_message, tenant_id, file_id),
            )
            await db.commit()

    async def list_files(
        self,
        tenant_id: str,
        collection_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FileRecord], int]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            if collection_name:
                count_cur = await db.execute(
                    "SELECT COUNT(*) FROM files WHERE tenant_id = ? AND collection_name = ?",
                    (tenant_id, collection_name),
                )
                rows_cur = await db.execute(
                    """
                    SELECT * FROM files
                    WHERE tenant_id = ? AND collection_name = ?
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (tenant_id, collection_name, limit, offset),
                )
            else:
                count_cur = await db.execute(
                    "SELECT COUNT(*) FROM files WHERE tenant_id = ?",
                    (tenant_id,),
                )
                rows_cur = await db.execute(
                    """
                    SELECT * FROM files
                    WHERE tenant_id = ?
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (tenant_id, limit, offset),
                )

            count_row = await count_cur.fetchone()
            total = int(count_row[0]) if count_row is not None else 0
            rows = await rows_cur.fetchall()
            return [_row_to_file_record(r) for r in rows], total

    async def delete_file(self, tenant_id: str, file_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                "DELETE FROM files WHERE tenant_id = ? AND file_id = ?",
                (tenant_id, file_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def mark_stuck_processing_as_failed(self, reason: str) -> int:
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                """
                UPDATE files
                SET status = 'failed', error_message = ?
                WHERE status = 'processing'
                """,
                (reason,),
            )
            await db.commit()
            return cursor.rowcount

    @staticmethod
    def _row_to_user(row: aiosqlite.Row) -> UserRecord:
        role_val = str(row["role"])
        valid_role: UserRole = "admin" if role_val == "admin" else "member"
        return UserRecord(
            user_id=str(row["user_id"]),
            username=str(row["username"]),
            password_hash=str(row["password_hash"]),
            tenant_id=str(row["tenant_id"]),
            role=valid_role,
            is_active=bool(int(row["is_active"])),
            created_at=datetime.fromisoformat(str(row["created_at"])),
        )

    @staticmethod
    def _row_to_api_key(row: aiosqlite.Row) -> ApiKeyRecord:
        last_used = row["last_used_at"]
        return ApiKeyRecord(
            key_id=str(row["key_id"]),
            user_id=str(row["user_id"]),
            name=str(row["name"]),
            key_prefix=str(row["key_prefix"]),
            key_hash=str(row["key_hash"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            last_used_at=datetime.fromisoformat(str(last_used)) if last_used is not None else None,
        )

    async def count_users(self) -> int:
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute("SELECT COUNT(*) FROM users")
            row = await cur.fetchone()
            return int(row[0]) if row is not None else 0

    async def get_user_by_username(self, username: str) -> UserRecord | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM users WHERE username = ?", (username,))
            row = await cur.fetchone()
            return self._row_to_user(row) if row is not None else None

    async def get_user_by_id(self, user_id: str) -> UserRecord | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = await cur.fetchone()
            return self._row_to_user(row) if row is not None else None

    async def create_user(self, user: UserRecord) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO users (
                    user_id, username, password_hash, tenant_id, role, is_active, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user.user_id,
                    user.username,
                    user.password_hash,
                    user.tenant_id,
                    user.role,
                    1 if user.is_active else 0,
                    user.created_at.isoformat(),
                ),
            )
            await db.commit()

    async def list_users_by_tenant(self, tenant_id: str) -> list[UserRecord]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM users WHERE tenant_id = ? ORDER BY created_at ASC", (tenant_id,)
            )
            rows = await cur.fetchall()
            return [self._row_to_user(r) for r in rows]

    async def create_api_key(self, api_key: ApiKeyRecord) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO api_keys (
                    key_id, user_id, name, key_prefix, key_hash, created_at, last_used_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    api_key.key_id,
                    api_key.user_id,
                    api_key.name,
                    api_key.key_prefix,
                    api_key.key_hash,
                    api_key.created_at.isoformat(),
                    api_key.last_used_at.isoformat() if api_key.last_used_at else None,
                ),
            )
            await db.commit()

    async def get_api_key_by_hash(self, key_hash: str) -> ApiKeyRecord | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM api_keys WHERE key_hash = ?", (key_hash,))
            row = await cur.fetchone()
            return self._row_to_api_key(row) if row is not None else None

    async def touch_api_key(self, key_id: str) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE api_keys SET last_used_at = ? WHERE key_id = ?",
                (datetime.now(UTC).isoformat(), key_id),
            )
            await db.commit()

    async def list_api_keys_by_user(self, user_id: str) -> list[ApiKeyRecord]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM api_keys WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
            )
            rows = await cur.fetchall()
            return [self._row_to_api_key(r) for r in rows]

    async def delete_api_key(self, user_id: str, key_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                "DELETE FROM api_keys WHERE user_id = ? AND key_id = ?", (user_id, key_id)
            )
            await db.commit()
            return cur.rowcount > 0
