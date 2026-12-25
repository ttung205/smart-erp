# ai-service — hướng dẫn cho AI coding agent

Áp dụng toàn bộ quy tắc gốc tại `../../CLAUDE.md`. File này chỉ bổ sung những gì riêng cho service AI.
Chi tiết route, 8 tầng kiến trúc, 49 tool, phân quyền và checklist nằm ở `.agents/rules/service-rules.md`. Hướng dẫn chạy và mô phỏng dữ liệu nằm ở `README.md`.

## Vai trò & Kiến trúc

- **Enterprise AI Agent 8 tầng** (chỉ đọc: kho phân tích và API GET của các service + sinh Action Card cho Frontend thực thi qua Gateway) và **phân tích BI/ML** (Holt-Winters, K-Means RFM, Credit Risk Scoring), kèm **MCP Server Adapter** (`/api/v1/ai/mcp`).
- Port `8010`, prefix gateway `/api/v1/ai/`.
- Stack: Python 3.12+, FastAPI + Uvicorn, Groq Cloud / Local LLM (Ollama/vLLM), pandas / statsmodels / scikit-learn, chromadb + fastembed (RAG tài liệu nội bộ), MySQL kho phân tích `erp_analytics_db`, Langfuse Tracing (tùy chọn).
- **Pythonic Clean Architecture 4 lớp** trong `app/`:
  - `app/domain/`: mô hình & quy tắc nghiệp vụ thuần Python (`models.py`, `policies.py`, `regions.py`) — cấm import FastAPI, pymysql, httpx.
  - `app/application/`: điều phối 8 tầng (`agent.py`, `guardrails.py`, `router.py`, `tools/` chia theo 5 phân hệ ERP).
  - `app/infrastructure/`: DB, ETL, LLM, RAG, ML, Semantic Cache, Observability, Logging.
  - `app/presentation/`: `envelope.py`, `deps.py`, `mcp_server.py`, `routers/` (`chat.py`, `analytics.py`, `observability.py`).

## Lệnh thường dùng

```bash
cd services/ai-service
.venv/Scripts/python -m uvicorn app.main:app --port 8010
.venv/Scripts/python -m unittest discover -s tests -p "test_*.py" -v
```

## Quy tắc riêng của service

1. **Chỉ đọc nghiệp vụ.** Tool phân tích chỉ SELECT trên kho `erp_analytics_db`; tool tra cứu trực tiếp chỉ gọi GET. Không ghi vào DB hay gọi API ghi của service nghiệp vụ.
2. **Không đọc database của service khác.** Dữ liệu đi qua ETL: gọi endpoint `/internal/exports/*` & `/internal/analytics/*` của từng service (`app/infrastructure/export_client.py`) rồi nạp vào kho phân tích.
   - Ngoại lệ cho dữ liệu cá nhân/tức thời (phép, công, lương, phê duyệt, chứng từ): tool trong `tools/live.py` gọi API GET của service bằng **JWT của người hỏi** (`infrastructure/live_client.py`), không dùng internal key. Service đích quyết định quyền và phạm vi.
3. **Tool & MCP lọc theo quyền người hỏi.** `available_tools(actor)` chỉ đưa cho LLM/MCP các tool người đó có quyền; `run_tool` kiểm tra lại trước khi chạy. Semantic Cache phân vùng theo `(as_of, permission_fingerprint)`. Cache này phân vùng theo quyền chứ không theo người, nên câu trả lời dùng tool live **không được** đọc/ghi cache. AI không có quyền tối cao.
4. **Số liệu do SQL/Python tính**, đã định dạng sẵn. LLM chỉ chọn tool và diễn giải, không tự cộng trừ.
5. **JWT**: tự xác thực HS256 bằng secret chung với identity-service (`app/presentation/deps.py`).
6. **Thời gian** dùng UTC (`datetime.now(timezone.utc)`), định dạng wire ISO 8601 có hậu tố `Z`. Cấm dùng giờ local server.
7. **Truy vết log**: mọi log record tự động gắn `service=ai-service`, `correlation_id`, `user_id` qua `app/infrastructure/logging_setup.py`.

## Việc cần biết trước khi sửa

- `POST /api/v1/ai/sync` và `GET /api/v1/ai/observability/metrics` chỉ cho `SUPER_ADMIN`.
- `data/*.db`, `simulator/.backup/`, `.env` là dữ liệu và cấu hình cục bộ. Không commit.
- Tài liệu RAG đọc từ `docs/knowledge/`. Đây là nội dung trả lời người dùng cuối, không phải quy tắc viết code.
