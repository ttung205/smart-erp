"""Tầng 08 — Observability: thu thập trace latency/token/intent/cache/error, gửi Langfuse (tùy chọn) và tính P50/P95/P99."""
from __future__ import annotations

import logging
import math
import threading
from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .. import config

log = logging.getLogger("ai.observability")


@dataclass
class TraceRecord:
    correlation_id: str
    user_id: int
    conversation_id: int
    message_id: int | None
    intent: str
    model: str
    cache_hit: bool = False
    blocked_category: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    total_latency_ms: int = 0
    llm_latency_ms: int = 0
    tool_latency_ms: int = 0
    tools_used: list[str] = field(default_factory=list)
    grounding_warnings: list[str] = field(default_factory=list)
    error_code: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * pct / 100.0) - 1))
    return ordered[idx]


class ObservabilityCollector:
    """Bộ gom telemetry trong bộ nhớ + đẩy Langfuse graceful (nếu cấu hình key và cài SDK)."""

    def __init__(self, max_traces: int = 1000) -> None:
        self._lock = threading.Lock()
        self._traces: deque[TraceRecord] = deque(maxlen=max_traces)
        self._langfuse = None
        self._langfuse_checked = False

    def _get_langfuse(self):
        if self._langfuse_checked:
            return self._langfuse
        self._langfuse_checked = True
        if not (config.LANGFUSE_PUBLIC_KEY and config.LANGFUSE_SECRET_KEY):
            return None
        try:
            from langfuse import Langfuse  # type: ignore

            self._langfuse = Langfuse(
                public_key=config.LANGFUSE_PUBLIC_KEY,
                secret_key=config.LANGFUSE_SECRET_KEY,
                host=config.LANGFUSE_HOST,
            )
            log.info("Đã kích hoạt Langfuse Tracing tại %s", config.LANGFUSE_HOST)
        except Exception as exc:
            log.warning("Không khởi tạo được Langfuse SDK (%s); tiếp tục dùng telemetry nội bộ", exc)
            self._langfuse = None
        return self._langfuse

    def record(self, trace: TraceRecord) -> None:
        with self._lock:
            self._traces.append(trace)
        self._emit_langfuse(trace)

    def _emit_langfuse(self, trace: TraceRecord) -> None:
        client = self._get_langfuse()
        if client is None:
            return
        try:
            lf_trace = client.trace(
                id=trace.correlation_id,
                name="ai-service.chat",
                user_id=str(trace.user_id),
                session_id=str(trace.conversation_id),
                metadata={
                    "intent": trace.intent,
                    "cache_hit": trace.cache_hit,
                    "blocked_category": trace.blocked_category,
                    "tools_used": trace.tools_used,
                    "grounding_warnings": trace.grounding_warnings,
                    "error_code": trace.error_code,
                },
            )
            lf_trace.generation(
                name="llm-completion",
                model=trace.model,
                usage={"input": trace.tokens_in, "output": trace.tokens_out},
                metadata={"llm_latency_ms": trace.llm_latency_ms, "tool_latency_ms": trace.tool_latency_ms},
            )
        except Exception as exc:
            log.warning("Gửi trace lên Langfuse thất bại: %s", exc)

    def summary(self, recent_limit: int = 20) -> dict:
        with self._lock:
            items = list(self._traces)
        total = len(items)
        latencies = [t.total_latency_ms for t in items]
        cache_hits = sum(1 for t in items if t.cache_hit)
        blocked = sum(1 for t in items if t.blocked_category)
        errors = sum(1 for t in items if t.error_code)
        tokens_in = sum(t.tokens_in for t in items)
        tokens_out = sum(t.tokens_out for t in items)
        intents = dict(Counter(t.intent for t in items))
        models = dict(Counter(t.model for t in items if t.model))
        return {
            "total_requests": total,
            "cache_hits": cache_hits,
            "cache_hit_rate_pct": round(cache_hits / total * 100.0, 1) if total else 0.0,
            "blocked_by_guardrail": blocked,
            "error_count": errors,
            "error_rate_pct": round(errors / total * 100.0, 1) if total else 0.0,
            "tokens_in_total": tokens_in,
            "tokens_out_total": tokens_out,
            "latency_ms": {
                "p50": _percentile(latencies, 50),
                "p95": _percentile(latencies, 95),
                "p99": _percentile(latencies, 99),
            },
            "by_intent": intents,
            "by_model": models,
            "langfuse_enabled": bool(config.LANGFUSE_PUBLIC_KEY and config.LANGFUSE_SECRET_KEY),
            "recent_traces": [asdict(t) for t in reversed(items[-recent_limit:])],
        }

    def clear(self) -> None:
        with self._lock:
            self._traces.clear()


collector = ObservabilityCollector()
