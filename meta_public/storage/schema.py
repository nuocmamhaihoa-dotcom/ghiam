from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

# Cột thêm sau lần scaffold đầu. create_all không ALTER bảng đã có.
_SQLITE_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "meta_pages": [
        ("graph_id", "VARCHAR(64)"),
        ("link", "VARCHAR(2048)"),
        ("fan_count", "INTEGER"),
        ("last_post_time", "DATETIME"),
    ],
    "meta_page_posts": [
        ("story", "TEXT"),
        ("full_picture", "VARCHAR(2048)"),
        ("status_type", "VARCHAR(64)"),
        ("comment_count", "INTEGER"),
        ("reaction_count", "INTEGER"),
        ("share_count", "INTEGER"),
        ("comments_synced_at", "DATETIME"),
    ],
    "meta_sync_runs": [
        ("comments_fetched", "INTEGER DEFAULT 0"),
    ],
    "meta_cl_jobs": [
        ("notebook_path", "VARCHAR(1024)"),
    ],
}


async def ensure_meta_schema(conn: AsyncConnection) -> None:
    dialect = conn.dialect.name
    if dialect != "sqlite":
        return
    for table, columns in _SQLITE_COLUMNS.items():
        existing = await conn.execute(text(f"PRAGMA table_info({table})"))
        names = {row[1] for row in existing.fetchall()}
        if not names:
            continue
        for name, ddl in columns:
            if name not in names:
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
