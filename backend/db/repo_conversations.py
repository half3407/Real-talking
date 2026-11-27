"""Conversation queries using the caller's connection."""

import json
from sqlite3 import Connection, Row


def _row_to_conversation(row: Row) -> dict:
    try:
        messages = json.loads(row["messages_json"] or "[]")
    except json.JSONDecodeError:
        messages = []
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "updatedAt": row["updated_at"],
        "createdAt": row["created_at"],
        "messages": messages if isinstance(messages, list) else [],
    }


def get_one(conn: Connection, user_id: str, conv_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM conversations WHERE user_id = ? AND id = ?", (user_id, conv_id)
    ).fetchone()
    return _row_to_conversation(row) if row else None


def list_full(conn: Connection, user_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM conversations WHERE user_id = ? ORDER BY updated_at DESC, id",
        (user_id,),
    )
    return [_row_to_conversation(row) for row in rows]


def upsert(conn: Connection, user_id: str, conversation: dict) -> None:
    cursor = conn.execute(
        """
        INSERT INTO conversations (id, user_id, title, updated_at, created_at, messages_json)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            updated_at = excluded.updated_at,
            created_at = excluded.created_at,
            messages_json = excluded.messages_json
        WHERE conversations.user_id = excluded.user_id
        """,
        (
            conversation["id"], user_id, conversation["title"],
            conversation["updatedAt"], conversation["createdAt"],
            json.dumps(conversation["messages"], ensure_ascii=False, allow_nan=False),
        ),
    )
    if cursor.rowcount == 0:
        raise PermissionError("conversation id belongs to another user")


def delete(conn: Connection, user_id: str, conv_id: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM conversations WHERE user_id = ? AND id = ?", (user_id, conv_id)
    )
    return cursor.rowcount > 0
