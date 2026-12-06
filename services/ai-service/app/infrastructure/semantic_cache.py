"""Tầng 07.1 — Semantic Response Cache (In-memory, phân vùng chặt theo quyền RBAC & ngày chốt dữ liệu as_of).

- Tái sử dụng model nhúng fastembed từ `knowledge.embed_text` (không nạp thêm model thứ hai).
- Nếu embedding chưa sẵn sàng, fallback nhẹ nhàng sang so khớp chuỗi chuẩn hóa chính xác.
- Hai user khác tập quyền KHÔNG BAO GIỜ dùng chung cache; tự vô hiệu hóa khi kho phân tích đồng bộ mới.
"""
from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from .. import config
from ..application.tools.common import unaccent
from ..domain.models import Actor
from . import knowledge

log = logging.getLogger("ai.cache")


@dataclass
class CachedAnswer:
    answer: str
    tools_used: list[str]
    as_of: str | None
    intent: str | None
    embedding: list[float] | None
    normalized_query: str
    created_at: float


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def permission_fingerprint(actor: Actor, permitted_tool_names: list[str]) -> str:
    """Dấu vân tay quyền hạn của người hỏi để phân vùng cache, chống rò rỉ dữ liệu chéo role."""
    action_flags = [
        p for p in ("purchase.create", "order.create", "quotation.create", "finance.approve")
        if actor.can(p)
    ]
    raw = "|".join([
        "SA" if actor.is_super_admin else "U",
        ",".join(sorted(permitted_tool_names)),
        ",".join(sorted(action_flags)),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class SemanticResponseCache:
    def __init__(self, *, embed_fn=None) -> None:
        self._lock = threading.Lock()
        # key = (partition_key, query_hash) -> CachedAnswer (OrderedDict để loại mục cũ nhất khi đầy)
        self._entries: OrderedDict[tuple[str, str], CachedAnswer] = OrderedDict()
        self._embed_fn = embed_fn or knowledge.embed_text

    def _evict_expired(self, now: float) -> None:
        ttl = config.SEMANTIC_CACHE_TTL_SECONDS
        expired = [k for k, v in self._entries.items() if now - v.created_at > ttl]
        for k in expired:
            del self._entries[k]

    def lookup(self, partition: str, query: str) -> tuple[CachedAnswer, float] | None:
        """Tìm câu trả lời tương đồng >= ngưỡng cấu hình trong cùng phân vùng (as_of + quyền)."""
        if not config.SEMANTIC_CACHE_ENABLED:
            return None
        norm = unaccent(query).strip()
        if not norm:
            return None
        vec = self._embed_fn(query)
        now = time.monotonic()
        threshold = config.SEMANTIC_CACHE_THRESHOLD

        with self._lock:
            self._evict_expired(now)
            best: tuple[CachedAnswer, float] | None = None
            for (part, _), entry in self._entries.items():
                if part != partition:
                    continue
                if entry.normalized_query == norm:
                    return entry, 1.0
                if vec is not None and entry.embedding is not None:
                    score = _cosine(vec, entry.embedding)
                    if score >= threshold and (best is None or score > best[1]):
                        best = (entry, score)
            return best

    def put(self, partition: str, query: str, *, answer: str, tools_used: list[str],
            as_of: str | None, intent: str | None) -> None:
        if not config.SEMANTIC_CACHE_ENABLED or not answer:
            return
        norm = unaccent(query).strip()
        if not norm:
            return
        vec = self._embed_fn(query)
        qhash = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
        key = (partition, qhash)
        now = time.monotonic()

        with self._lock:
            self._evict_expired(now)
            self._entries[key] = CachedAnswer(
                answer=answer,
                tools_used=list(tools_used),
                as_of=as_of,
                intent=intent,
                embedding=vec,
                normalized_query=norm,
                created_at=now,
            )
            self._entries.move_to_end(key)
            while len(self._entries) > config.SEMANTIC_CACHE_MAX_ENTRIES:
                self._entries.popitem(last=False)

    def clear(self) -> int:
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
        if count:
            log.info("Đã xóa %d mục Semantic Response Cache sau khi dữ liệu kho thay đổi", count)
        return count

    def size(self) -> int:
        with self._lock:
            return len(self._entries)


cache = SemanticResponseCache()
