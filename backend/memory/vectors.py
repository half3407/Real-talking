# -*- coding: utf-8 -*-
"""
Memory 事实向量缓存（读路径 / 日后向量 M4 共用）。

目标：
  - 条数 > FULL_INJECT_MAX 做语义 Top-K 时，**不要每轮 encode 全表**
  - 点卡只 encode(query) 一次；事实向量命中缓存则复用
  - 文案变更（同 id 不同 text）自动失效重算

缓存键：fact id + 正文（正文变了视为未命中）。
存储：进程内 dict；可选落盘（重启后免冷启动全表重算）。

不写入 Chroma 用户库；与 knowledge RAG 的 collection 分离。
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Protocol

from rag import config as rag_config

# 与 retrieve 截断一致，避免「展示用截断文」与「缓存键」不一致
_FACT_MAX = 120

# 进程内：id -> {"text": str, "vec": list[float]}
_cache: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()

# 落盘路径（gitignore 的 data 目录）
_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DISK_PATH = os.environ.get(
    "RT_MEMORY_VEC_CACHE",
    os.path.join(_BACKEND_ROOT, "data", "memory_vec_cache.json"),
)
_disk_loaded = False


class _EmbedderProto(Protocol):
    def encode(self, text: str) -> list[float]: ...
    def encode_batch(self, texts: list[str]) -> list[list[float]]: ...


def _clip_text(text: str) -> str:
    t = (text or "").strip()
    if len(t) > _FACT_MAX:
        t = t[:_FACT_MAX] + "…"
    return t


def _ensure_disk_loaded() -> None:
    global _disk_loaded
    if _disk_loaded:
        return
    with _lock:
        if _disk_loaded:
            return
        _disk_loaded = True
        if not os.path.isfile(_DISK_PATH):
            return
        try:
            with open(_DISK_PATH, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError, TypeError):
            return
        # 模型名不一致则丢弃整盘缓存（向量空间不同）
        if raw.get("model") != rag_config.EMBEDDING_MODEL_NAME:
            return
        items = raw.get("items") or {}
        if not isinstance(items, dict):
            return
        for fid, meta in items.items():
            if not isinstance(meta, dict):
                continue
            text = meta.get("text")
            vec = meta.get("vec")
            if not fid or not text or not isinstance(vec, list) or not vec:
                continue
            _cache[str(fid)] = {"text": str(text), "vec": [float(x) for x in vec]}


def _schedule_disk_save() -> None:
    """同步写盘（条目不多时足够；失败忽略）。"""
    try:
        os.makedirs(os.path.dirname(_DISK_PATH) or ".", exist_ok=True)
        payload = {
            "model": rag_config.EMBEDDING_MODEL_NAME,
            "items": {
                fid: {"text": meta["text"], "vec": meta["vec"]}
                for fid, meta in _cache.items()
            },
        }
        tmp = _DISK_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, _DISK_PATH)
    except OSError:
        pass


def cache_stats() -> dict[str, Any]:
    _ensure_disk_loaded()
    with _lock:
        return {
            "entries": len(_cache),
            "disk_path": _DISK_PATH,
            "model": rag_config.EMBEDDING_MODEL_NAME,
        }


def invalidate(fact_id: str | None = None) -> None:
    """清一条或清空全部。"""
    _ensure_disk_loaded()
    with _lock:
        if fact_id is None:
            _cache.clear()
        else:
            _cache.pop(str(fact_id), None)
    _schedule_disk_save()


def get_or_encode_fact_vectors(
    facts: list[dict[str, str]],
    emb: _EmbedderProto,
) -> tuple[list[list[float]], dict[str, Any]]:
    """
    为 normalize 后的 facts（含 id/text）返回与顺序对齐的向量列表。

    返回：
      vectors: 与 facts 等长
      meta: { hits, misses, encoded, cache_size }
    """
    _ensure_disk_loaded()
    if not facts:
        return [], {"hits": 0, "misses": 0, "encoded": 0, "cache_size": 0}

    vectors: list[list[float] | None] = [None] * len(facts)
    miss_idx: list[int] = []
    hits = 0

    with _lock:
        for i, f in enumerate(facts):
            fid = str(f.get("id") or f"idx_{i}")
            text = _clip_text(f.get("text") or "")
            ent = _cache.get(fid)
            if ent and ent.get("text") == text and ent.get("vec"):
                vectors[i] = ent["vec"]
                hits += 1
            else:
                miss_idx.append(i)

    encoded = 0
    if miss_idx:
        texts = [_clip_text(facts[i].get("text") or "") or " " for i in miss_idx]
        if len(texts) == 1:
            new_vecs = [emb.encode(texts[0])]
        else:
            new_vecs = emb.encode_batch(texts)
        encoded = len(new_vecs)
        with _lock:
            for j, i in enumerate(miss_idx):
                fid = str(facts[i].get("id") or f"idx_{i}")
                text = _clip_text(facts[i].get("text") or "")
                vec = list(new_vecs[j])
                vectors[i] = vec
                _cache[fid] = {"text": text, "vec": vec}
        _schedule_disk_save()

    # 理论上无 None
    out = [v if v is not None else [] for v in vectors]
    with _lock:
        size = len(_cache)
    return out, {
        "hits": hits,
        "misses": len(miss_idx),
        "encoded": encoded,
        "cache_size": size,
    }
