"""Bounded, process-local cache for memory embeddings."""

from __future__ import annotations

import hmac
import secrets
import threading
from collections import OrderedDict
from time import monotonic
from typing import Protocol

from rag import config as rag_config

_MAX_ENTRIES = 512
_TTL_SECONDS = 300
_cache_key = secrets.token_bytes(32)
_cache: OrderedDict[tuple[bytes, bytes], tuple[float, list[float]]] = OrderedDict()
_lock = threading.Lock()


class _EmbedderProto(Protocol):
    def encode(self, text: str) -> list[float]: ...
    def encode_batch(self, texts: list[str]) -> list[list[float]]: ...


def _digest(text: str) -> bytes:
    return hmac.digest(_cache_key, text.encode(), "sha256")


def _prune(now: float) -> None:
    for key, (expiry, _) in list(_cache.items()):
        if expiry <= now:
            del _cache[key]


def cache_stats() -> dict:
    with _lock:
        _prune(monotonic())
        return {"entries": len(_cache), "model": rag_config.EMBEDDING_MODEL_NAME}


def invalidate(fact_id: str | None = None) -> None:
    """Clear all cached vectors or every version of a single fact in this process."""
    with _lock:
        if fact_id is None:
            _cache.clear()
        else:
            digest = _digest(fact_id)
            for key in list(_cache):
                if key[0] == digest:
                    del _cache[key]


def get_or_encode_fact_vectors(
    facts: list[dict[str, str]], emb: _EmbedderProto
) -> tuple[list[list[float]], dict]:
    texts = [fact["text"] for fact in facts]
    keys = [(_digest(fact["id"]), _digest(fact["text"])) for fact in facts]
    vectors: list[list[float]] = [[] for _ in facts]
    missing = []
    with _lock:
        _prune(monotonic())
        for index, key in enumerate(keys):
            entry = _cache.get(key)
            if entry is None:
                missing.append(index)
            else:
                vectors[index] = entry[1]
                _cache.move_to_end(key)

    missing_texts = [texts[index] for index in missing]
    if len(missing_texts) == 1:
        encoded = [emb.encode(missing_texts[0])]
    else:
        encoded = emb.encode_batch(missing_texts) if missing_texts else []

    with _lock:
        expiry = monotonic() + _TTL_SECONDS
        for index, vector in zip(missing, encoded, strict=True):
            vectors[index] = list(vector)
            _cache[keys[index]] = (expiry, vectors[index])
            _cache.move_to_end(keys[index])
        while len(_cache) > _MAX_ENTRIES:
            _cache.popitem(last=False)
        size = len(_cache)

    return vectors, {
        "hits": len(facts) - len(missing),
        "misses": len(missing),
        "encoded": len(encoded),
        "cache_size": size,
    }
