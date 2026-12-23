"""Chạy thử mọi tool với tham số mặc định để xem cấu trúc kết quả và kích thước (phục vụ sinh dữ liệu v3)."""
import json, sys
sys.stdout.reconfigure(encoding="utf-8")
from app.domain.models import Actor
from app.application.tools import TOOLS, run_tool
admin = Actor(999001, "Probe", "p@x", ["SUPER_ADMIN"], set())
ARGS = {"product_info": {"query": "tủ lạnh", "limit": 3}, "product_trend": {"product": "tủ lạnh"},
        "supplier_info": {"query": "a", "limit": 3}, "stock_card_trace": {"sku": "x"},
        "search_company_policy": {"query": "quy trình tạo đơn bán"}, "procurement_fast_order": {"sku": "x"},
        "instant_quote_check": {"sku": "x", "customer_code": "y"}, "create_sales_order_nlp": {"customer_code": "y", "items": []},
        "suggest_accessory_bundle": {"sku": "x"}, "credit_risk_precheck": {"customer_code": "y"},
        "eoffice_doc_summarizer_dispatch": {"content": "Tờ trình xin mua 10 máy lạnh cho kho Hà Nội"},
        "compare_sales": {"period_a_start": "2026-10-01", "period_a_end": "2026-10-31", "period_b_start": "2026-09-01", "period_b_end": "2026-09-30"}}
for t in TOOLS:
    r = run_tool(admin, t.name, ARGS.get(t.name, {"limit": 3} if "limit" in t.parameters["properties"] else {}))
    s = json.dumps(r, ensure_ascii=False, default=str)
    keys = {k: (type(v).__name__ + (f"[{len(v)}]" if isinstance(v, (list, dict)) else "")) for k, v in r.items()}
    print(f"## {t.name} ({len(s)} ký tự) {keys}")
