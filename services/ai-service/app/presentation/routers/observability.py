"""Router Tầng 08 — Observability Metrics (Admin) và User Feedback Loop (Like/Dislike câu trả lời)."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...domain.models import Actor
from ...infrastructure import observability, semantic_cache, store
from ..deps import current_actor
from ..envelope import ok

router = APIRouter(tags=["Observability & Feedback"])


class FeedbackRequest(BaseModel):
    rating: Literal[1, -1]
    comment: str | None = Field(default=None, max_length=500)


@router.post("/messages/{message_id}/feedback")
def submit_feedback(message_id: int, body: FeedbackRequest, actor: Actor = Depends(current_actor)):
    """Người dùng đánh giá câu trả lời của trợ lý AI (+1 Thích / -1 Chưa hài lòng)."""
    saved = store.upsert_feedback(actor.id, message_id, body.rating, body.comment)
    if saved is None:
        raise HTTPException(404, detail="Không tìm thấy câu trả lời của trợ lý trong hội thoại của bạn")
    return ok(saved)


@router.get("/observability/metrics")
def get_observability_metrics(recent_limit: int = 20, actor: Actor = Depends(current_actor)):
    """Bảng theo dõi hiệu năng, token, tỷ lệ cache hit, guardrail và phản hồi người dùng (Chỉ SUPER_ADMIN)."""
    if not actor.is_super_admin:
        raise HTTPException(403, detail="Chỉ quản trị hệ thống được xem chỉ số giám sát AI")
    limit = max(1, min(recent_limit, 100))
    summary = observability.collector.summary(recent_limit=limit)
    summary["semantic_cache_entries"] = semantic_cache.cache.size()
    summary["feedback"] = store.feedback_summary()
    return ok(summary)
