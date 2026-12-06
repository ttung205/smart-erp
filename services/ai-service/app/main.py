"""Entrypoint FastAPI của ai-service (cấu trúc Clean Architecture 4 lớp).

    uvicorn app.main:app --port 8010
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import config
from .infrastructure import knowledge, ml, semantic_cache, store, warehouse
from .infrastructure.llm import LLMError
from .infrastructure.logging_setup import bind_log_user, configure_logging
from .presentation import mcp_server
from .presentation.envelope import CORRELATION_HEADER, bind_correlation_id, fail
from .presentation.routers import analytics, chat, observability

configure_logging()
log = logging.getLogger("ai")


async def sync_loop() -> None:
    while True:
        try:
            counts = await asyncio.to_thread(warehouse.sync)
            # Kho vừa được thay: huấn luyện lại mô hình để màn hình phân tích thấy giao dịch mới
            if counts.get("swapped"):
                semantic_cache.cache.clear()
                await asyncio.to_thread(ml.warmup_cache)
        except Exception:
            log.exception("Đồng bộ kho phân tích lỗi")
        await asyncio.sleep(config.SYNC_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.init()
    task: asyncio.Task | None = None
    if config.WAREHOUSE_SYNC_ENABLED and not warehouse.is_ready():
        try:
            await asyncio.to_thread(warehouse.sync)
        except Exception:
            log.exception("Không thể đồng bộ kho phân tích khi khởi động; dịch vụ tiếp tục ở trạng thái degraded")
    # Khởi động và nạp trước mô hình Machine Learning & Analytics vào In-memory Cache
    await asyncio.to_thread(ml.warmup_cache)
    try:
        await asyncio.to_thread(knowledge.warmup)
    except Exception:
        log.exception("Không dựng được index tài liệu nội bộ khi khởi động; tool search_company_policy sẽ thử lại khi được gọi")
    if config.WAREHOUSE_SYNC_ENABLED:
        task = asyncio.create_task(sync_loop())
    yield
    if task is not None:
        task.cancel()


app = FastAPI(
    title="Smart ERP - AI Service API",
    description="Trợ lý AI chỉ đọc và phân tích dữ liệu (BI, dự báo, phân khúc khách hàng). Yêu cầu Bearer JWT, quyền được kiểm tra theo từng route.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if config.DOCS_ENABLED else None,
    redoc_url="/redoc" if config.DOCS_ENABLED else None,
    openapi_url="/openapi.json" if config.DOCS_ENABLED else None,
)


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    correlation_id = bind_correlation_id(request.headers.get(CORRELATION_HEADER))
    bind_log_user("anonymous")
    response = await call_next(request)
    response.headers[CORRELATION_HEADER] = correlation_id
    return response


@app.exception_handler(HTTPException)
async def http_error(_, exc: HTTPException):
    return JSONResponse(fail(exc.status_code, str(exc.detail)), status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(_, exc: RequestValidationError):
    return JSONResponse(fail(422, "Dữ liệu gửi lên không hợp lệ.", details=jsonable_encoder(exc.errors())), status_code=422)


@app.exception_handler(LLMError)
async def llm_error(_, exc: LLMError):
    if exc.status == 500:
        return JSONResponse(fail(500, str(exc), code="INTERNAL_SERVER_ERROR"), status_code=500)
    return JSONResponse(fail(503, str(exc), code="DEPENDENCY_UNAVAILABLE"), status_code=503)


app.add_api_route("/health", chat.health, methods=["GET"], tags=["AI Assistant"])

api_router = APIRouter(prefix="/api/v1/ai")
api_router.include_router(chat.router)
api_router.include_router(analytics.router)
api_router.include_router(observability.router)
api_router.include_router(mcp_server.router)
app.include_router(api_router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=config.PORT)
