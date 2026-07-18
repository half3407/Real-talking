# -*- coding: utf-8 -*-
"""
文本切块（写库前处理）

职责：把一篇长文切成多段较短文本，便于「一段 → 一个向量」。
切块在函数里完成，原始 knowledge_seed.md 可以保持整篇不动。

写库流程：原文 → split_text() → 多块 → 每块 embedding → 入库
检索：query 通常不在这里切（阶段 A 整句一个向量）；Top-K 在 retrieve 里。
"""


def split_text(text: str, max_size: int = 200) -> list[str]:
    """
    按中文句子边界切分，尽量不超过 max_size。

    策略（从粗到细）：
      1. 先按 。！？等句子结束符切开
      2. 单句仍过长则按 ，； 再切
      3. 仍过长则硬切，保证不丢字

    返回：非空字符串列表，每项将对应库里的一条记录。
    """
    text = (text or "").strip()
    if not text:
        return []

    # 先按段落分，避免无关主题粘在同一块
    paragraphs = [p.strip() for p in text.replace("\r\n", "\n").split("\n") if p.strip()]
    chunks: list[str] = []
    for para in paragraphs:
        # 跳过 markdown 标题、引用说明行（seed 文件顶部的教学注释）
        if para.startswith("#") or para.startswith(">"):
            continue
        chunks.extend(_split_paragraph(para, max_size))
    return chunks


def _split_paragraph(text: str, max_size: int) -> list[str]:
    """把一段话按句号等切成不超过 max_size 的块。"""
    if len(text) <= max_size:
        return [text]

    sentences = _split_by_delimiters(text, "。！？!?；;\n")
    result: list[str] = []
    buf = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        # 单句本身就超长 → 再细切
        if len(sent) > max_size:
            if buf:
                result.append(buf)
                buf = ""
            result.extend(_split_long_sentence(sent, max_size))
            continue
        # 拼进当前缓冲仍不超长
        if not buf:
            buf = sent
        elif len(buf) + len(sent) <= max_size:
            buf += sent
        else:
            result.append(buf)
            buf = sent
    if buf:
        result.append(buf)
    return result


def _split_long_sentence(sentence: str, max_size: int) -> list[str]:
    """超长单句：先按逗号切，再不行就硬切。"""
    parts = _split_by_delimiters(sentence, "，,、；;")
    result: list[str] = []
    buf = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(part) > max_size:
            if buf:
                result.append(buf)
                buf = ""
            # 硬切
            for i in range(0, len(part), max_size):
                result.append(part[i : i + max_size])
            continue
        if not buf:
            buf = part
        elif len(buf) + len(part) <= max_size:
            buf += part
        else:
            result.append(buf)
            buf = part
    if buf:
        result.append(buf)
    return result


def _split_by_delimiters(text: str, delimiters: str) -> list[str]:
    """
    按分隔符切开，但把分隔符留在前一段末尾（保留语义）。
    例：'啊。嗯！' → ['啊。', '嗯！']
    """
    parts: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in delimiters:
            parts.append(buf)
            buf = ""
    if buf:
        parts.append(buf)
    return parts
