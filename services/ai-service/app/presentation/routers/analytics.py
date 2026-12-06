"""Router Machine Learning & Business Intelligence Dashboard."""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException

from ... import config
from ...domain.models import Actor
from ...infrastructure import ml, warehouse
from ..deps import current_actor, require_analytics_actor
from ..envelope import ok

log = logging.getLogger("ai.analytics")
router = APIRouter(prefix="/analytics", tags=["Analytics & ML"])


@router.get("/overview")
def analytics_overview(actor: Actor = Depends(require_analytics_actor)):
    """Trả về các thẻ chỉ số KPI kinh doanh tổng quan cho Dashboard BI (Yêu cầu JWT)."""
    return ok(ml.get_analytics_overview())


@router.get("/forecast")
def analytics_forecast(actor: Actor = Depends(require_analytics_actor)):
    """Dự báo doanh số 30 ngày tới kèm dải tin cậy 95% và chuỗi lịch sử 24 tháng (Yêu cầu JWT)."""
    return ok(ml.get_sales_forecast())


@router.get("/rfm-clusters")
def analytics_rfm_clusters(cluster_key: str | None = None, actor: Actor = Depends(require_analytics_actor)):
    """Phân khúc khách hàng RFM (K-Means k=4), Silhouette Score và danh sách khách hàng (Yêu cầu JWT)."""
    data = ml.get_rfm_clusters()
    if cluster_key:
        filtered = [c for c in data["clusters"] if c["key"] == cluster_key]
        return ok({**data, "clusters": filtered})
    return ok(data)


@router.get("/credit-risk")
def analytics_credit_risk(actor: Actor = Depends(require_analytics_actor)):
    """Danh sách các khoản công nợ có rủi ro cao nhất cần ưu tiên thu hồi (Yêu cầu JWT)."""
    return ok(ml.get_credit_risk())


@router.post("/refresh")
async def analytics_refresh(actor: Actor = Depends(current_actor)):
    """Tái huấn luyện mô hình ML từ dữ liệu hiện có. Chỉ đồng bộ ETL khi ETL được bật và người gọi là Super Admin."""
    if not actor.is_super_admin and not actor.can("ai.use"):
        raise HTTPException(403, detail="Chỉ quản trị viên được làm mới mô hình phân tích")
    sync_counts = None
    if config.WAREHOUSE_SYNC_ENABLED and actor.is_super_admin:
        try:
            sync_counts = await asyncio.to_thread(warehouse.sync)
        except Exception:
            log.exception("Đồng bộ kho phân tích lỗi khi làm mới mô hình")
    await asyncio.to_thread(ml.warmup_cache)
    return ok({"message": "Đã huấn luyện lại mô hình phân tích từ dữ liệu hiện có.", "synced": sync_counts})
