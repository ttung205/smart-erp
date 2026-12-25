# Quy tắc chi tiết — ai-service

Đọc cùng `../../../../CLAUDE.md` (gốc repo) và `../../CLAUDE.md` (tổng quan service).

## 1. Hợp đồng API (15 đường dẫn)

| Route | Phương thức | Xác thực | Ghi chú |
|---|---|---|---|
| `/api/v1/ai/health`, `/health` | GET | không | trạng thái model, LLM, kho phân tích |
| `/api/v1/ai/chat` | POST | JWT (`ai.use`) | `{message (1–2000), conversation_id?}` → `{conversation_id, message_id, answer, tools_used, as_of, action_schema, intent, cache_hit}` |
| `/api/v1/ai/conversations` | GET | JWT | lịch sử hội thoại của chính người dùng |
| `/api/v1/ai/conversations/{id}` | GET, DELETE | JWT | chỉ thao tác trên hội thoại của mình |
| `/api/v1/ai/messages/{id}/feedback` | POST | JWT | đánh giá câu trả lời trợ lý (`rating: 1 \| -1`, `comment?`) |
| `/api/v1/ai/sync` | POST | JWT + `SUPER_ADMIN` | đồng bộ kho phân tích ngay & xóa Semantic Cache nếu swap |
| `/api/v1/ai/observability/metrics` | GET | JWT + `SUPER_ADMIN` | telemetry P50/P95/P99, cache hit, guardrail, tokens, feedback |
| `/api/v1/ai/mcp` | POST | JWT | cổng JSON-RPC 2.0 chuẩn MCP (Tools, Resources, Prompts có RBAC) |
| `/api/v1/ai/mcp/manifest` | GET | JWT | danh mục Tools, Resources, Prompts theo quyền của người gọi |
| `/api/v1/ai/analytics/overview` | GET | JWT + `ai.use` / `finance.view` / `SUPER_ADMIN` | KPI tổng quan |
| `/api/v1/ai/analytics/forecast` | GET | như trên | dự báo doanh số theo ngày (Holt-Winters) |
| `/api/v1/ai/analytics/rfm-clusters` | GET | như trên | phân khúc khách hàng (KMeans, 4 cụm), lọc `cluster_key` |
| `/api/v1/ai/analytics/credit-risk` | GET | như trên | rủi ro công nợ |
| `/api/v1/ai/analytics/refresh` | POST | JWT + `ai.use` / `SUPER_ADMIN` | huấn luyện lại mô hình; ETL chỉ chạy khi bật cấu hình và là `SUPER_ADMIN` |

Quy tắc chung:
- Envelope do `app/presentation/envelope.py` tạo: `ok()` và `fail()` có `meta.correlation_id` và `meta.timestamp`.
- Mã lỗi chuẩn: `UNAUTHENTICATED` (401), `PERMISSION_DENIED` (403), `RESOURCE_NOT_FOUND` (404), `VALIDATION_FAILED` (422), `DEPENDENCY_UNAVAILABLE` (503).
- Thời gian: UTC (`datetime.now(timezone.utc)`), định dạng wire ISO 8601 có hậu tố `Z`.

## 2. Bản đồ 8 Tầng Enterprise AI Agent

| Tầng | Module | Chức năng |
|---|---|---|
| 01 Model | `app/infrastructure/llm.py` | Groq Cloud + Fallback 429 + Local LLM (Ollama/vLLM) + usage tokens |
| 02 System Prompt | `app/application/agent.py` | Dynamic injection `name`, `roles`, `as_of`, `synced_at`, `denied` |
| 03 RAG | `app/infrastructure/knowledge.py` | ChromaDB in-process + FastEmbed ONNX trên `docs/knowledge/` (4 nhóm) |
| 04 Tools & MCP | `app/application/tools/` + `app/presentation/mcp_server.py` | 49 tools (34 trên kho phân tích chia 5 phân hệ ERP, 15 tra cứu trực tiếp API trong `tools/live.py`) + MCP JSON-RPC 2.0 (Tools, Resources, Prompts) |
| 05 Phân quyền | `app/presentation/deps.py` + `app/application/tools/registry.py` | JWT HS256, tiền lọc `available_tools`, hậu kiểm `run_tool`, `can_execute` |
| 06 Guardrails | `app/application/guardrails.py` | Input (chống Prompt Injection/Exfiltration/SQLi) & Output (PII, Citation, Grounding) |
| 07 Cache + Router | `app/application/router.py` + `app/infrastructure/semantic_cache.py` | Smart Intent Router (`chitchat/rag/copilot/ml/sql/live`; câu không khớp từ khóa nào thì không gửi nhóm `live`) + Semantic Cache phân vùng RBAC |
| 08 Observability | `app/infrastructure/observability.py` + `app/presentation/routers/observability.py` | Langfuse (tùy chọn), `ai_traces`, P50/P95/P99, Feedback Loop (`message_feedback`) |

## 3. ETL và kho phân tích

- `app/infrastructure/warehouse.py`: đồng bộ định kỳ (`SYNC_INTERVAL_SECONDS`), dựng bảng `*_new` (gồm cả `stock_by_warehouse`) rồi `RENAME TABLE` nguyên tử.
- Khi kho được hoán đổi (`swapped == 1`), xóa `semantic_cache.cache.clear()` và gọi `ml.warmup_cache()`.

## 4. Kiểm thử

- `tests/test_live_tools.py`: tool tra cứu trực tiếp (chuyển tiếp JWT, RBAC, lỗi API, routing).
- `tests/test_idmap.py`: ánh xạ mã nội bộ.
- `tests/test_export_etl.py`: ETL qua export API.
- `tests/test_envelope.py`: chuẩn envelope & correlation ID.
- `tests/test_stage1_architecture.py`: domain policies, RBAC tools, UTC, structured logging, Local LLM.
- `tests/test_stage2_guardrails_router.py`: Guardrails Input/Output, Smart Intent Router, Semantic Cache isolation, Agent pipeline.
- `tests/test_stage3_tools_and_knowledge.py`: tài liệu `policy/`, 12 tools mở rộng & RBAC.
- `tests/test_stage4_mcp_observability.py`: MCP Server JSON-RPC 2.0, Observability Collector & Feedback Loop.
- `tests/smoke_tools.py`: chạy thử tool trên kho MySQL thật.

## 5. Checklist trước khi bàn giao

- [ ] Domain (`app/domain/`) không import FastAPI, pymysql, httpx, chromadb hay pandas.
- [ ] Tool mới khai báo `permissions` và `TOOL_SCOPE` đúng; chỉ SELECT trên `erp_analytics_db`, hoặc (tool live) chỉ GET API bằng JWT người hỏi.
- [ ] Tool trả dữ liệu riêng theo người phải thuộc `LIVE_TOOL_NAMES` để không vào Semantic Cache.
- [ ] Tool live mới có từ khóa trong `_INTENT_KEYWORDS["live"]`, nếu không model không nhận được tool đó.
- [ ] Số liệu tính bằng SQL/Python, không để LLM tính.
- [ ] Thời gian UTC chuẩn, không dùng `datetime.now()` hay `date.today()`.
- [ ] Không commit `.env`, `data/*.db`, `scratch/`, `simulator/.backup/`.
