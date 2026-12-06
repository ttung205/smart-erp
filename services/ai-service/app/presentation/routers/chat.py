"""Router hội thoại trợ lý AI và đồng bộ kho phân tích."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ... import config
from ...application import agent
from ...domain.models import Actor
from ...infrastructure import semantic_cache, store, warehouse
from ..deps import current_actor
from ..envelope import ok

router = APIRouter(tags=["AI Assistant"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = None


@router.get("/health")
def health():
    return ok({
        "service": "ai-service",
        "model": config.GROQ_MODEL,
        "llm_configured": bool(config.GROQ_API_KEY) or ("api.groq.com" not in (config.GROQ_BASE_URL or "").lower()),
        "analytics_ready": warehouse.is_ready(),
        "warehouse_sync_enabled": config.WAREHOUSE_SYNC_ENABLED,
    })


@router.post("/chat")
async def chat(body: ChatRequest, actor: Actor = Depends(current_actor)):
    result = await agent.ask(actor, body.message.strip(), body.conversation_id)
    return ok(result.__dict__)


@router.get("/conversations")
def conversations(actor: Actor = Depends(current_actor)):
    return ok(store.list_conversations(actor.id))


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: int, actor: Actor = Depends(current_actor)):
    messages = store.conversation_messages(actor.id, conversation_id)
    if messages is None:
        raise HTTPException(404, detail="Không tìm thấy hội thoại")
    return ok(messages)


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, actor: Actor = Depends(current_actor)):
    if not store.delete_conversation(actor.id, conversation_id):
        raise HTTPException(404, detail="Không tìm thấy hội thoại")
    return ok(True)


@router.post("/sync")
async def sync_now(actor: Actor = Depends(current_actor)):
    if not actor.is_super_admin:
        raise HTTPException(403, detail="Chỉ quản trị hệ thống được đồng bộ thủ công")
    counts = await asyncio.to_thread(warehouse.sync)
    if counts.get("swapped"):
        semantic_cache.cache.clear()
    return ok(counts)
