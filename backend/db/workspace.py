"""Account workspace snapshots, versioned mutations, and guest imports."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from sqlite3 import Connection
from uuid import NAMESPACE_URL, uuid5

from db import repo_conversations as conversations
from db import repo_memory as memory
from db.session import get_connection


class WorkspaceError(Exception):
    def __init__(self, status: int, code: str, message: str, **fields):
        self.status = status
        self.detail = {"code": code, "message": message, **fields}
        super().__init__(code)


@dataclass(frozen=True)
class Mutation:
    id: str
    base_revision: int
    fingerprint: str

    @classmethod
    def from_request(cls, key, revision, method, path, body) -> Mutation:
        try:
            canonical = json.dumps(
                [method, path, revision, body],
                allow_nan=False,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except ValueError:
            raise WorkspaceError(400, "INVALID_REQUEST", "请求包含无效的 JSON 数据。") from None
        return cls(key, revision, hashlib.sha256(canonical).hexdigest())


def _revision(conn: Connection, user_id: str) -> int:
    row = conn.execute(
        "SELECT workspace_revision FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise WorkspaceError(401, "UNAUTHORIZED", "账号不存在。")
    return row["workspace_revision"]


def read_memory(conn: Connection, user_id: str) -> dict:
    return {
        "memory_enabled": memory.get_enabled(conn, user_id),
        "items": memory.list_items(conn, user_id),
    }


def get_snapshot(user_id: str) -> dict:
    with get_connection("read") as conn:
        return {
            "workspace_revision": _revision(conn, user_id),
            "conversations": conversations.list_full(conn, user_id),
            "memory": read_memory(conn, user_id),
        }


def apply_mutation(
    user_id: str, mutation: Mutation, operation: Callable[[Connection], dict]
) -> dict:
    with get_connection("write") as conn:
        recorded = conn.execute(
            "SELECT fingerprint, result_json FROM workspace_mutations "
            "WHERE user_id = ? AND mutation_id = ?",
            (user_id, mutation.id),
        ).fetchone()
        if recorded:
            if recorded["fingerprint"] != mutation.fingerprint:
                raise WorkspaceError(409, "MUTATION_ID_REUSED", "变更标识已用于另一份请求。")
            return json.loads(recorded["result_json"])

        revision = _revision(conn, user_id)
        if revision != mutation.base_revision:
            raise WorkspaceError(
                412, "REVISION_CONFLICT", "云端数据已变化，请重新核对后同步。",
                current_revision=revision,
            )

        result = {
            **operation(conn),
            "workspace_revision": revision + 1,
            "mutation_id": mutation.id,
        }
        conn.execute(
            "UPDATE users SET workspace_revision = ? WHERE id = ?",
            (result["workspace_revision"], user_id),
        )
        conn.execute(
            "INSERT INTO workspace_mutations (user_id, mutation_id, fingerprint, result_json) "
            "VALUES (?, ?, ?, ?)",
            (user_id, mutation.id, mutation.fingerprint, json.dumps(result, ensure_ascii=False)),
        )
        return result


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _timestamp(item: dict, field: str, fallback: int) -> int:
    value = item[field]
    return fallback if value is None else value


def conversation_fields(raw: dict) -> dict:
    """Fields reproducible from the fingerprint-verified request on a retry."""
    return {"id": raw["id"], "title": raw["title"] or "", "messages": raw["messages"]}


def _conversation(raw: dict, old: dict | None, now: int, mode: str) -> dict:
    prior = old or {"createdAt": now, "updatedAt": now}
    created = _timestamp(raw, "createdAt", prior["createdAt"])
    if old and mode != "replace":
        created = old["createdAt"]
    updated = _timestamp(raw, "updatedAt", now if mode == "save" else prior["updatedAt"])
    return {**conversation_fields(raw), "createdAt": created, "updatedAt": updated}


def _memory_item(raw: dict, old: dict | None, now: int) -> dict:
    prior = old or {"created_at": now, "updated_at": now}
    return {
        **raw,
        "status": raw["status"] or "active",
        "fact_text": (raw["fact_text"] or "").strip(),
        "source_quote": (raw["source_quote"] or "")[:500],
        "prompt_to_user": raw["prompt_to_user"] or "",
        "category": raw["category"] or "",
        "origin": raw["origin"] or "manual",
        "action_hint": raw["action_hint"] or "new",
        "created_at": _timestamp(raw, "created_at", prior["created_at"]),
        "updated_at": _timestamp(raw, "updated_at", prior["updated_at"]),
    }


_STORES = {"conversations": conversations, "memory_items": memory}


def _owner(conn: Connection, kind: str, item_id: str) -> str | None:
    row = conn.execute(
        "SELECT user_id FROM workspace_import_ids WHERE kind = ? AND target_id = ?",
        (kind, item_id),
    ).fetchone()
    if row is None:
        # kind comes from the fixed repository names used by this module.
        row = conn.execute(
            f"SELECT user_id FROM {kind} WHERE id = ?", (item_id,)
        ).fetchone()
    return row["user_id"] if row else None


def _check_owner(conn: Connection, user_id: str, kind: str, item_id: str) -> None:
    if _owner(conn, kind, item_id) not in (None, user_id):
        raise WorkspaceError(409, "ITEM_ID_CONFLICT", "条目标识已被占用。")


def save_conversation(conn: Connection, user_id: str, raw: dict) -> dict:
    conv_id = raw["id"]
    _check_owner(conn, user_id, "conversations", conv_id)
    old = conversations.get_one(conn, user_id, conv_id)
    item = _conversation(raw, old, _now_ms(), "save")
    conversations.upsert(conn, user_id, item)
    # The replay log needs only the timestamps. The request supplies the diary text.
    return {"createdAt": item["createdAt"], "updatedAt": item["updatedAt"]}


def delete_conversation(conn: Connection, user_id: str, conv_id: str) -> dict:
    if not conversations.delete(conn, user_id, conv_id):
        raise WorkspaceError(404, "CONVERSATION_NOT_FOUND", "对话不存在。")
    return {"ok": True}


def _items_by_id(items: list[dict]) -> dict[str, dict]:
    indexed = {item["id"]: item for item in items}
    if len(indexed) != len(items):
        raise WorkspaceError(400, "DUPLICATE_ITEM_ID", "同一批数据包含重复条目标识。")
    return indexed


def _apply_items(
    conn: Connection, user_id: str, kind: str, mode: str,
    old_items: dict, new_items: dict, source_items: dict,
) -> dict:
    store = _STORES[kind]
    timestamp = "updatedAt" if kind == "conversations" else "updated_at"
    summary = {"created": 0, "updated": 0, "skipped": 0, "deleted": 0}
    if mode == "replace":
        for item_id in old_items.keys() - new_items.keys():
            summary["deleted"] += store.delete(conn, user_id, item_id)

    for item_id, item in new_items.items():
        old = old_items.get(item_id)
        older = (mode == "merge" and old is not None
                 and old[timestamp] > (source_items[item_id][timestamp] or 0))
        if older or old == item:
            summary["skipped"] += 1
            continue
        store.upsert(conn, user_id, item)
        summary["updated" if old is not None else "created"] += 1
    return summary


def _save_memory_enabled(conn: Connection, user_id: str, enabled: bool | None) -> bool:
    if enabled is not None:
        memory.set_enabled(conn, user_id, enabled)
        return enabled
    return memory.get_enabled(conn, user_id)


def save_memory(conn: Connection, user_id: str, items: list[dict], enabled: bool | None) -> dict:
    source = _items_by_id(items)
    old = _items_by_id(memory.list_items(conn, user_id))
    now = _now_ms()
    for item_id in source:
        _check_owner(conn, user_id, "memory_items", item_id)
    prepared = {
        item_id: _memory_item(item, old.get(item_id), now) for item_id, item in source.items()
    }
    _apply_items(conn, user_id, "memory_items", "replace", old, prepared, source)
    return {
        "ok": True,
        "count": len(prepared),
        "memory_enabled": _save_memory_enabled(conn, user_id, enabled),
    }


def _import_target(conn: Connection, user_id: str, kind: str, source_id: str) -> str:
    mapped = conn.execute(
        "SELECT target_id FROM workspace_import_ids WHERE user_id = ? AND kind = ? AND source_id = ?",
        (user_id, kind, source_id),
    ).fetchone()
    if mapped:
        return mapped["target_id"]

    target = source_id
    if _owner(conn, kind, source_id) not in (None, user_id):
        target = "import_" + uuid5(NAMESPACE_URL, json.dumps([user_id, kind, source_id])).hex
        if _owner(conn, kind, target) is not None:
            raise WorkspaceError(409, "IMPORT_ID_MAPPING_FAILED", "无法为导入条目分配标识。")
    # A request can also refer to an already mapped target by its cloud ID.
    conn.execute(
        "INSERT INTO workspace_import_ids (user_id, kind, source_id, target_id) "
        "VALUES (?, ?, ?, ?) ON CONFLICT(kind, target_id) DO NOTHING",
        (user_id, kind, source_id, target),
    )
    return target


def _map_items(conn: Connection, user_id: str, kind: str, source: dict) -> tuple[dict, dict]:
    targets = {key: _import_target(conn, user_id, kind, key) for key in source}
    items = _items_by_id([{**item, "id": targets[key]} for key, item in source.items()])
    return items, {key: value for key, value in targets.items() if key != value}


def import_guest(conn: Connection, user_id: str, payload: dict, mode: str) -> dict:
    raw_convs = _items_by_id(payload["conversations"])
    raw_memory = _items_by_id(payload["memory_items"])
    conv_source, conv_map = _map_items(conn, user_id, "conversations", raw_convs)
    mem_source, mem_map = _map_items(conn, user_id, "memory_items", raw_memory)
    older_mappings = {
        row["source_id"]: row["target_id"]
        for row in conn.execute(
            "SELECT source_id, target_id FROM workspace_import_ids "
            "WHERE user_id = ? AND kind = 'memory_items' AND source_id != target_id",
            (user_id,),
        )
    }
    for item in mem_source.values():
        related = item["related_id"]
        item["related_id"] = older_mappings.get(related, related)

    old_convs = _items_by_id(conversations.list_full(conn, user_id))
    old_memory = _items_by_id(memory.list_items(conn, user_id))
    now = _now_ms()
    prepared_convs = {
        key: _conversation(item, old_convs.get(key), now, mode)
        for key, item in conv_source.items()
    }
    prepared_memory = {
        key: _memory_item(item, old_memory.get(key), now) for key, item in mem_source.items()
    }
    conv_summary = _apply_items(
        conn, user_id, "conversations", mode, old_convs, prepared_convs, conv_source
    )
    mem_summary = _apply_items(
        conn, user_id, "memory_items", mode, old_memory, prepared_memory, mem_source
    )
    return {
        "ok": True,
        "mode": mode,
        "conversations_upserted": conv_summary["created"] + conv_summary["updated"],
        "memory_upserted": mem_summary["created"] + mem_summary["updated"],
        "memory_enabled": _save_memory_enabled(conn, user_id, payload["memory_enabled"]),
        "summary": {"conversations": conv_summary, "memory": mem_summary},
        "id_map": {"conversations": conv_map, "memory": mem_map},
    }
