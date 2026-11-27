# -*- coding: utf-8 -*-
"""SQLite 连接与建表。库文件：backend/data/app.db"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Literal

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_DIR = os.path.join(_BACKEND_ROOT, "data")
DB_PATH = os.environ.get("RT_DB_PATH", os.path.join(_DATA_DIR, "app.db"))


def init_db() -> None:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with get_connection() as conn:
        conn.executescript(
            """
            BEGIN IMMEDIATE;

            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                avatar_id INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                workspace_revision INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                messages_json TEXT NOT NULL DEFAULT '[]',
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE INDEX IF NOT EXISTS idx_conv_user_updated
                ON conversations(user_id, updated_at DESC);

            CREATE TABLE IF NOT EXISTS memory_items (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL,
                fact_text TEXT NOT NULL DEFAULT '',
                source_quote TEXT NOT NULL DEFAULT '',
                prompt_to_user TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                confidence REAL,
                origin TEXT NOT NULL DEFAULT 'manual',
                action_hint TEXT NOT NULL DEFAULT 'new',
                related_id TEXT,
                segment_hash TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                resolved_at INTEGER,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE INDEX IF NOT EXISTS idx_mem_user_status
                ON memory_items(user_id, status);

            CREATE TABLE IF NOT EXISTS user_settings (
                user_id TEXT PRIMARY KEY,
                memory_enabled INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS workspace_mutations (
                user_id TEXT NOT NULL REFERENCES users(id),
                mutation_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                result_json TEXT NOT NULL,
                PRIMARY KEY (user_id, mutation_id)
            );

            CREATE TABLE IF NOT EXISTS workspace_import_ids (
                user_id TEXT NOT NULL REFERENCES users(id),
                kind TEXT NOT NULL,
                source_id TEXT NOT NULL,
                target_id TEXT NOT NULL,
                PRIMARY KEY (user_id, kind, source_id),
                UNIQUE (kind, target_id)
            );
            """
        )
        # Keep older account records and start their workspace revisions at 0.
        cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "display_name" not in cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN display_name TEXT NOT NULL DEFAULT ''"
            )
        if "avatar_id" not in cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN avatar_id INTEGER NOT NULL DEFAULT 1"
            )
        if "workspace_revision" not in cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN workspace_revision INTEGER NOT NULL DEFAULT 0"
            )


@contextmanager
def get_connection(transaction: Literal["read", "write"] | None = None):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        if transaction == "read":
            conn.execute("BEGIN")
        elif transaction == "write":
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
