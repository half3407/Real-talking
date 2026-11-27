"""Memory queries using the caller's connection."""

from sqlite3 import Connection

_FIELDS = (
    "id", "status", "fact_text", "source_quote", "prompt_to_user", "category",
    "confidence", "origin", "action_hint", "related_id", "segment_hash",
    "created_at", "updated_at", "resolved_at",
)
_COLUMNS = ", ".join(_FIELDS)
_PLACEHOLDERS = ", ".join("?" for _ in _FIELDS)
_UPDATES = ", ".join(f"{field} = excluded.{field}" for field in _FIELDS[1:])


def get_enabled(conn: Connection, user_id: str) -> bool:
    row = conn.execute(
        "SELECT memory_enabled FROM user_settings WHERE user_id = ?", (user_id,)
    ).fetchone()
    return bool(row and row["memory_enabled"])


def set_enabled(conn: Connection, user_id: str, enabled: bool) -> None:
    conn.execute(
        "INSERT INTO user_settings (user_id, memory_enabled) VALUES (?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET memory_enabled = excluded.memory_enabled",
        (user_id, enabled),
    )


def list_items(conn: Connection, user_id: str) -> list[dict]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM memory_items WHERE user_id = ? ORDER BY updated_at DESC, id",
        (user_id,),
    )
    items = [dict(row) for row in rows]
    for item in items:
        item["origin"] = item["origin"] or "manual"
        item["action_hint"] = item["action_hint"] or "new"
    return items


def upsert(conn: Connection, user_id: str, item: dict) -> None:
    cursor = conn.execute(
        f"""
        INSERT INTO memory_items (user_id, {_COLUMNS}) VALUES (?, {_PLACEHOLDERS})
        ON CONFLICT(id) DO UPDATE SET {_UPDATES}
        WHERE memory_items.user_id = excluded.user_id
        """,
        (user_id, *(item[field] for field in _FIELDS)),
    )
    if cursor.rowcount == 0:
        raise PermissionError("memory id belongs to another user")


def delete(conn: Connection, user_id: str, item_id: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM memory_items WHERE user_id = ? AND id = ?", (user_id, item_id)
    )
    return cursor.rowcount > 0
