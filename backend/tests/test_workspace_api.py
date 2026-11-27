"""Version checks, replay, and importer behavior against temporary SQLite files."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from auth.jwt_util import create_access_token
from db import repo_conversations, session


ROOT = "/api/me"


def _account(client, username="workspace_tester"):
    response = client.post("/api/auth/register", json={"username": username, "password": "pass1234"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _headers(auth, revision, key):
    return {**auth, "If-Match": f'"{revision}"', "Idempotency-Key": key}


def _snapshot(client, auth):
    response = client.get(f"{ROOT}/workspace", headers=auth)
    assert response.status_code == 200, response.text
    assert response.headers["etag"] == f'"{response.json()["workspace_revision"]}"'
    return response.json()


def _conversation(item_id, text="simulated-diary", stamp=10):
    return {"id": item_id, "title": text, "messages": [{"role": "user", "content": text}],
            "createdAt": 7, "updatedAt": stamp}


def _put(client, auth, revision, key, conversation):
    return client.put(f"{ROOT}/conversations/{conversation['id']}", json=conversation,
                      headers=_headers(auth, revision, key))


def _import(client, auth, revision, key, **body):
    return client.post(f"{ROOT}/import-local", json=body, headers=_headers(auth, revision, key))


@pytest.mark.parametrize("losing_method", ["put", "delete"])
def test_two_devices_cannot_overwrite_or_delete_at_a_stale_revision(client, losing_method):
    auth = _account(client)
    assert _put(client, auth, 0, "create", _conversation("journal")).status_code == 200
    device_a = _snapshot(client, auth)
    device_b = _snapshot(client, auth)
    assert device_a == device_b
    revision = device_a["workspace_revision"]
    updated = _conversation("journal", "device A", 11)
    assert _put(client, auth, revision, "save-A", updated).status_code == 200
    if losing_method == "put":
        response = _put(client, auth, revision, "save-B", _conversation("journal", "device B"))
    else:
        response = client.delete(f"{ROOT}/conversations/journal",
                                 headers=_headers(auth, revision, "delete-B"))
    assert response.status_code == 412
    assert response.json()["detail"] == {
        "code": "REVISION_CONFLICT", "current_revision": revision + 1,
        "message": "云端数据已变化，请重新核对后同步。",
    }
    assert _snapshot(client, auth)["conversations"] == [updated]


def test_concurrent_duplicate_waits_for_original_and_replays(client):
    auth = _account(client)
    rendezvous = Barrier(2)

    def submit():
        rendezvous.wait(timeout=5)
        return _put(client, auth, 0, "same-key", _conversation("journal"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        first, second = [future.result(timeout=10) for future in futures]
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.headers["etag"] == second.headers["etag"] == '"1"'
    assert _snapshot(client, auth)["workspace_revision"] == 1


def test_concurrent_write_and_delete_allow_one_commit(client):
    auth = _account(client)
    original = _conversation("shared")
    assert _put(client, auth, 0, "initial", original).status_code == 200
    assert _snapshot(client, auth)["workspace_revision"] == 1
    updated = _conversation("shared", "incoming update", 11)
    rendezvous = Barrier(2)

    def save():
        rendezvous.wait(timeout=5)
        return _put(client, auth, 1, "save", updated)

    def delete():
        rendezvous.wait(timeout=5)
        return client.delete(f"{ROOT}/conversations/shared", headers=_headers(auth, 1, "delete"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        save_future, delete_future = pool.submit(save), pool.submit(delete)
        saved, deleted = save_future.result(timeout=10), delete_future.result(timeout=10)
    assert {saved.status_code, deleted.status_code} == {200, 412}
    result = _snapshot(client, auth)
    assert result["workspace_revision"] == 2
    assert result["conversations"] == ([updated] if saved.status_code == 200 else [])


def test_replay_after_later_commit_and_key_reuse_checks_request_identity(client):
    auth = _account(client)
    draft = _conversation("journal")
    draft.pop("createdAt")
    draft.pop("updatedAt")
    first = _put(client, auth, 0, "lost-response", draft)
    assert first.status_code == 200
    memory = client.put(f"{ROOT}/memory", json={"memory_enabled": True, "items": [{"id": "fact"}]},
                        headers=_headers(auth, 1, "memory"))
    assert memory.status_code == 200
    assert memory.json() == {
        "ok": True, "count": 1, "workspace_revision": 2,
        "mutation_id": "memory", "memory_enabled": True,
    }
    retry = _put(client, auth, 0, "lost-response", draft)
    assert retry.json() == first.json()
    assert retry.headers["etag"] == '"1"'
    for response in [
        _put(client, auth, 0, "lost-response", {**draft, "title": "edited"}),
        _put(client, auth, 2, "lost-response", draft),
        _put(client, auth, 0, "lost-response", {**draft, "id": "other-target"}),
        _put(client, auth, 0, "lost-response", {**draft, "extra": "different raw body"}),
        client.delete(f"{ROOT}/conversations/journal", headers=_headers(auth, 0, "lost-response")),
    ]:
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "MUTATION_ID_REUSED"
    stale_memory = client.put(f"{ROOT}/memory", json={"memory_enabled": False},
                              headers=_headers(auth, 1, "stale-memory"))
    assert stale_memory.status_code == 412
    assert _snapshot(client, auth)["memory"]["items"][0]["id"] == "fact"
    deleted = client.delete(f"{ROOT}/conversations/journal", headers=_headers(auth, 2, "remove"))
    deleted_retry = client.delete(f"{ROOT}/conversations/journal", headers=_headers(auth, 2, "remove"))
    assert deleted.status_code == 200 and deleted_retry.json() == deleted.json()
    assert _snapshot(client, auth)["workspace_revision"] == 3
    with session.get_connection() as conn:
        record = conn.execute(
            "SELECT result_json FROM workspace_mutations WHERE mutation_id = 'lost-response'"
        ).fetchone()
    assert set(json.loads(record["result_json"])) == {
        "createdAt", "updatedAt", "workspace_revision", "mutation_id",
    }


def test_headers_and_sensitive_validation_errors(client):
    auth = _account(client)
    path = f"{ROOT}/conversations/journal"
    missing = client.put(path, json=_conversation("journal"), headers=auth)
    assert missing.status_code == 428
    for invalid_tag in ("0", 'W/"0"', "*", '"9223372036854775808"', '"0", "1"'):
        response = client.put(path, json=_conversation("journal"), headers={
            **auth, "If-Match": invalid_tag, "Idempotency-Key": "valid-key",
        })
        assert response.status_code == 400 and response.json()["detail"]["code"] == "INVALID_MUTATION_HEADERS"
    invalid_key = _put(client, auth, 0, "two,keys", _conversation("journal"))
    assert invalid_key.status_code == 400
    invalid_import = _import(client, auth, 0, "invalid", mode="replace",
                             memory_items=[{"id": "fact", "updated_at": "private-test-journal"}])
    assert invalid_import.status_code == 422
    assert invalid_import.json()["detail"]["code"] == "INVALID_REQUEST"
    assert "private-test-journal" not in invalid_import.text
    assert _snapshot(client, auth)["workspace_revision"] == 0


@pytest.mark.parametrize("failure_table", ["memory_items", "workspace_mutations"])
def test_import_rolls_back_even_if_failure_happens_late(client, caplog, failure_table):
    auth = _account(client)
    first = _import(client, auth, 0, "first", memory_enabled=True,
                    conversations=[_conversation("old")], memory_items=[{"id": "old-fact"}])
    assert first.status_code == 200
    before = _snapshot(client, auth)
    with session.get_connection("write") as conn:
        conn.execute(f"""
            CREATE TRIGGER fail_stage BEFORE INSERT ON {failure_table}
            BEGIN SELECT RAISE(ABORT, 'simulated-private-trigger-error'); END
        """)
    data = {"mode": "replace", "memory_enabled": False,
            "conversations": [_conversation("replacement")], "memory_items": [{"id": "new-fact"}]}
    failure = _import(client, auth, 1, "replace", **data)
    assert failure.status_code == 500
    assert failure.json()["detail"]["code"] == "WORKSPACE_WRITE_FAILED"
    assert "simulated-private-trigger-error" not in failure.text + caplog.text
    assert _snapshot(client, auth) == before
    with session.get_connection("write") as conn:
        assert conn.execute("SELECT count(*) FROM workspace_import_ids").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM workspace_mutations").fetchone()[0] == 1
        conn.execute("DROP TRIGGER fail_stage")
    successful_retry = _import(client, auth, 1, "replace", **data)
    assert successful_retry.status_code == 200
    assert successful_retry.json()["summary"] == {
        kind: {"created": 1, "updated": 0, "skipped": 0, "deleted": 1}
        for kind in ("conversations", "memory")
    }
    assert _snapshot(client, auth)["memory"]["memory_enabled"] is False
    assert _import(client, auth, 1, "replace", **data).json() == successful_retry.json()


def test_import_mapping_repeat_replace_and_merge_stats(client):
    alice, bob = [_account(client, username) for username in ("workspace_alice", "workspace_bob")]
    payload = {
        "conversations": [_conversation("guest:user:journal")],
        "memory_items": [
            {"id": "guest:user:original", "fact_text": "test fact", "updated_at": 10},
            {"id": "guest:user:related", "related_id": "guest:user:original", "updated_at": 11},
        ],
    }
    first = _import(client, alice, 0, "import", **payload)
    second = _import(client, bob, 0, "import", **payload)
    assert first.status_code == second.status_code == 200
    assert first.json()["id_map"] == {"conversations": {}, "memory": {}}
    mapping = second.json()["id_map"]
    assert set(mapping["conversations"]) == {"guest:user:journal"}
    assert set(mapping["memory"]) == {"guest:user:original", "guest:user:related"}
    assert len(set(mapping["memory"].values())) == 2
    actual = _snapshot(client, bob)
    assert actual["conversations"][0]["id"] == mapping["conversations"]["guest:user:journal"]
    assert actual["memory"]["items"][0]["related_id"] == mapping["memory"]["guest:user:original"]
    repeated = _import(client, bob, 1, "repeat", **payload).json()
    assert repeated["id_map"] == mapping
    assert repeated["memory_upserted"] == repeated["conversations_upserted"] == 0
    assert repeated["summary"]["memory"]["skipped"] == 2
    changed = {**payload, "conversations": [_conversation("guest:user:journal", "older", 8)],
               "memory_items": [{**payload["memory_items"][0], "fact_text": "new", "updated_at": 13}]}
    merged = _import(client, bob, 2, "merge-newer", **changed).json()
    assert merged["summary"]["conversations"]["skipped"] == 1
    assert merged["summary"]["memory"]["updated"] == 1
    replaced = _import(client, bob, 3, "replace", mode="replace", **changed).json()
    assert replaced["summary"]["conversations"]["updated"] == 1
    assert replaced["summary"]["memory"] == {"created": 0, "updated": 0, "skipped": 1, "deleted": 1}
    assert _import(client, bob, 3, "replace", mode="replace", **changed).json() == replaced
    assert _import(client, bob, 4, "empty", mode="replace").status_code == 200
    assert _import(client, alice, 1, "clear", mode="replace").status_code == 200
    assert _import(client, bob, 5, "reimport", **payload).json()["id_map"] == mapping


def test_snapshot_reads_revision_and_memory_from_same_transaction(client, monkeypatch):
    auth = _account(client)
    with session.get_connection() as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    original = repo_conversations.list_full

    def read_after_other_device_writes(conn, user_id):
        # get_snapshot has already read the revision when this function runs.
        response = client.put(f"{ROOT}/memory", json={"memory_enabled": True, "items": [{"id": "fresh"}]},
                              headers=_headers(auth, 0, "other-device"))
        assert response.status_code == 200
        return original(conn, user_id)

    monkeypatch.setattr(repo_conversations, "list_full", read_after_other_device_writes)
    assert _snapshot(client, auth) == {
        "workspace_revision": 0, "conversations": [],
        "memory": {"memory_enabled": False, "items": []},
    }
    monkeypatch.setattr(repo_conversations, "list_full", original)
    assert _snapshot(client, auth)["workspace_revision"] == 1


def test_existing_database_migrates_and_keeps_rows(client):
    # Recreate the earlier account schema in the test's isolated database.
    with session.get_connection("write") as conn:
        conn.execute("DROP TABLE workspace_mutations")
        conn.execute("DROP TABLE workspace_import_ids")
        for column in ("workspace_revision", "display_name", "avatar_id"):
            conn.execute(f"ALTER TABLE users DROP COLUMN {column}")
        conn.execute("INSERT INTO users VALUES ('legacy', 'old_name', 'simulated_hash', 1, 2)")
        conn.execute(
            "INSERT INTO conversations VALUES (?, ?, ?, ?, ?, ?)",
            ("old", "legacy", "old title", 2, 1, '[{"role":"user","content":"old body"}]'),
        )
        conn.execute("INSERT INTO user_settings VALUES ('legacy', 1)")
        conn.execute(
            "INSERT INTO memory_items (id, user_id, status, fact_text, created_at, updated_at) "
            "VALUES ('fact', 'legacy', 'active', 'old fact', 1, 2)"
        )
    session.init_db()
    session.init_db()
    auth = {"Authorization": "Bearer " + create_access_token("legacy", "old_name")}
    snapshot = _snapshot(client, auth)
    assert snapshot["workspace_revision"] == 0
    assert snapshot["conversations"][0]["messages"][0]["content"] == "old body"
    assert snapshot["memory"]["items"][0]["fact_text"] == "old fact"
    assert snapshot["memory"]["memory_enabled"]
    assert client.get(f"{ROOT}/profile", headers=auth).json()["display_name"] == "old_name"
    assert _put(client, auth, 0, "edit-old", _conversation("old")).json()["createdAt"] == 1
    assert _snapshot(client, auth)["workspace_revision"] == 1
