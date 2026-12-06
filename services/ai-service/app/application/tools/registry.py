"""Đăng ký tool cho trợ lý AI (Tầng 04 Tools và Tầng 05 Phân quyền).

Mỗi tool khai báo schema (định dạng OpenAI function calling), quyền cần có và handler. `available_tools` chỉ đưa
cho LLM các tool người hỏi có quyền; `run_tool` kiểm tra lại quyền trước khi chạy. AI không có quyền tối cao."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ...domain.models import Actor
from ...infrastructure import db as database
from ...infrastructure import knowledge
from .common import DATE_PROPS, FILTER_PROPS, GROUP_EXPR, SALES_PERMS, _open_connections
from .executive import demand_forecast, eoffice_doc_summarizer_dispatch, executive_root_cause_bi, search_company_policy
from .finance import (cash_flow_forecast_30d, credit_risk_precheck, credit_risk_radar, ledger_subledger_reconcile,
                      receivables_report, suggest_credit_action)
from .inventory import (cycle_count_dispatcher, inter_warehouse_transfer_plan, inventory_status,
                        slow_moving_deadstock_radar, stock_card_trace, warehouse_slotting_rebalance)
from .procurement import (procurement_fast_order, purchase_price_variance_alert, purchase_report,
                          resolve_matching_discrepancy, suggest_restock_plan, supplier_info,
                          supplier_scorecard_evaluate)
from .sales import (compare_sales, create_sales_order_nlp, customer_info, instant_quote_check, order_list,
                    product_info, product_trend, rfm_customer_segmentation, sales_report, suggest_accessory_bundle,
                    suggest_churn_retention)

@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    permissions: tuple[str, ...]
    handler: Callable[[Actor, dict], dict]

    def schema(self) -> dict:
        # Tham số tùy chọn cho phép null: một số model (gpt-oss) gửi null thay vì bỏ trống
        params = {**self.parameters, "properties": {}}
        for key, prop in self.parameters["properties"].items():
            if key not in self.parameters.get("required", []):
                prop = {**prop, "type": [prop["type"], "null"]}
                if "enum" in prop:
                    prop["enum"] = [*prop["enum"], None]
            params["properties"][key] = prop
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": params}}


def obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


TOOLS: list[Tool] = [
    Tool("sales_report", "Revenue (before VAT), quantity, orders, estimated gross profit for a date range, "
         "optionally grouped and filtered.",
         obj({**DATE_PROPS, "group_by": {"type": "string", "enum": list(GROUP_EXPR)},
              "top_n": {"type": "integer"}, **FILTER_PROPS}), SALES_PERMS, sales_report),
    Tool("compare_sales", "Compare revenue between two periods (e.g. this month vs last month), optionally grouped.",
         obj({"period_a_start": {"type": "string"}, "period_a_end": {"type": "string"},
              "period_b_start": {"type": "string"}, "period_b_end": {"type": "string"},
              "group_by": {"type": "string", "enum": ["none", "category", "brand", "customer_type", "region",
                                                      "salesperson", "product", "customer"]},
              "top_n": {"type": "integer"}, **FILTER_PROPS},
             ["period_a_start", "period_a_end", "period_b_start", "period_b_end"]), SALES_PERMS, compare_sales),
    Tool("inventory_status", "Stock status with days of cover and incoming POs.",
         obj({"mode": {"type": "string", "enum": ["low_stock", "out_of_stock", "overstock", "slow_moving", "all"]},
              "category": FILTER_PROPS["category"], "brand": FILTER_PROPS["brand"],
              "product": FILTER_PROPS["product"], "limit": {"type": "integer"}}), ("inventory.view",), inventory_status),
    Tool("product_info", "Look up products: list price, stock, last 90 days sales.",
         obj({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
         ("catalog.view",), product_info),
    Tool("product_trend", "Monthly sales of one product.",
         obj({"product": FILTER_PROPS["product"]}, ["product"]), (*SALES_PERMS, "inventory.view"), product_trend),
    Tool("customer_info", "Look up/list customers: contact, 12-month revenue, last purchase, debt. "
         "sort=inactive finds customers not buying for long.",
         obj({"query": {"type": "string"}, "customer_type": FILTER_PROPS["customer_type"],
              "region": FILTER_PROPS["region"], "province": {"type": "string"},
              "sort": {"type": "string", "enum": ["revenue", "inactive"]}, "limit": {"type": "integer"}}),
         ("customer.view",), customer_info),
    Tool("receivables_report", "Accounts receivable: top debtors, overdue, aging buckets.",
         obj({"mode": {"type": "string", "enum": ["top_debtors", "overdue", "aging"]},
              "customer": FILTER_PROPS["customer"], "customer_type": FILTER_PROPS["customer_type"],
              "top_n": {"type": "integer"}}), ("finance.view",), receivables_report),
    Tool("purchase_report", "Purchasing: open POs, late POs, supplier performance (value, lead time, late rate; "
         "sort=late_rate to find suppliers delivering late most often).",
         obj({"mode": {"type": "string", "enum": ["open_orders", "late_orders", "supplier_performance"]},
              "sort": {"type": "string", "enum": ["value", "late_rate"]},
              "supplier": {"type": "string"}, "product": FILTER_PROPS["product"], **DATE_PROPS,
              "limit": {"type": "integer"}}), ("purchase.view",), purchase_report),
    Tool("supplier_info", "Look up suppliers by name/code/brand: payment terms, contacts.",
         obj({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
         ("supplier.view", "purchase.view"), supplier_info),
    Tool("stock_card_trace", "Thẻ kho của một sản phẩm theo INTERNAL CODE ĐẦY ĐỦ: tồn đầu kỳ, tổng nhập, tổng xuất, tồn cuối kỳ "
         "và từng phát sinh nhập/xuất theo số chứng từ, kho, người thực hiện.",
         obj({"sku": {"type": "string", "description": "Bắt buộc: Internal Code đầy đủ (ví dụ CFS-13VDM-COM)"},
              "start_date": {"type": "string", "description": "YYYY-MM-DD, mặc định 30 ngày trước ngày dữ liệu"},
              "end_date": {"type": "string", "description": "YYYY-MM-DD, mặc định ngày dữ liệu"},
              "warehouse_id": {"type": "integer", "description": "Chỉ xem một kho"},
              "limit": {"type": "integer", "description": "Số phát sinh hiển thị, tối đa 50"}}, ["sku"]),
         ("inventory.view",), stock_card_trace),
    Tool("purchase_price_variance_alert", "Cảnh báo biến động giá mua (PPV): dòng đơn mua có đơn giá lệch quá ngưỡng so với "
         "giá nhập bình quân 90 ngày trước, xếp theo ảnh hưởng chi phí.",
         obj({"start_date": {"type": "string", "description": "YYYY-MM-DD, mặc định 30 ngày trước ngày dữ liệu"},
              "end_date": {"type": "string", "description": "YYYY-MM-DD"},
              "threshold_percent": {"type": "number", "description": "Ngưỡng lệch giá %, mặc định 5"},
              "direction": {"type": "string", "enum": ["increase", "decrease", "both"]},
              "supplier": {"type": "string", "description": "Lọc theo tên hoặc mã NCC"},
              "product": {"type": "string", "description": "Lọc theo Internal Code hoặc tên sản phẩm"},
              "limit": {"type": "integer"}}),
         ("purchase.view",), purchase_price_variance_alert),
    Tool("order_list", "Sales orders by date range, customer, status "
         "(PENDING_APPROVAL, APPROVED, PROCESSING, COMPLETED, CANCELLED, REJECTED).",
         obj({**DATE_PROPS, "customer": FILTER_PROPS["customer"], "status": {"type": "string"},
              "order_number": {"type": "string"}, "limit": {"type": "integer"}}), ("order.view",), order_list),

    # --- Nhóm 1: Predictive ML Tools
    Tool("demand_forecast", "Dự báo doanh số chuỗi thời gian bằng Machine Learning (theo ngày 30 ngày tới kèm dải tin cậy 95% hoặc theo tháng Quý IV/2026).",
         obj({"mode": {"type": "string", "enum": ["daily", "monthly"]}, "limit_days": {"type": "integer"}}),
         SALES_PERMS, demand_forecast),
    Tool("rfm_customer_segmentation", "Phân cụm khách hàng RFM bằng K-Means (k=4: VIP, Loyal, Potential, At-Risk / Chưa phát sinh đơn) kèm chỉ số R-F-M và khách hàng tiêu biểu.",
         obj({"cluster": {"type": "string", "enum": ["all", "vip", "loyal", "potential", "at_risk"]},
              "limit_sample": {"type": "integer"}}),
         ("customer.view", "report.view"), rfm_customer_segmentation),
    Tool("credit_risk_radar", "Đánh giá rủi ro tín dụng và công nợ quá hạn bằng mô hình Credit Risk Scoring (tỷ lệ thu hồi nợ, các khoản nợ có nguy cơ cao).",
         obj({"risk_level": {"type": "string", "enum": ["all", "HIGH", "MEDIUM", "LOW"]}, "limit": {"type": "integer"}}),
         ("finance.view",), credit_risk_radar),

    # --- Nhóm 2: Prescriptive Recommendation Tools
    Tool("suggest_restock_plan", "Đề xuất kế hoạch nhập kho thông minh: tính toán các sản phẩm sắp hết hàng hoặc tồn kho dưới ngưỡng an toàn theo tốc độ bán thực tế và đề xuất số lượng cần đặt.",
         obj({"category": FILTER_PROPS["category"],
              "urgency": {"type": "string", "enum": ["urgent", "warning", "all"]},
              "target_cover_days": {"type": "integer"},
              "limit": {"type": "integer"}}),
         ("inventory.view", "purchase.view"), suggest_restock_plan),
    Tool("slow_moving_deadstock_radar", "Hàng tồn chậm luân chuyển / tồn chết: mã còn tồn nhưng lâu không bán, "
         "phân theo tuổi tồn, vốn ứ đọng, chi phí giữ hàng ước tính và kịch bản xả hàng.",
         obj({"category": FILTER_PROPS["category"], "brand": FILTER_PROPS["brand"],
              "product": {"type": "string", "description": "Lọc theo Internal Code hoặc tên sản phẩm"},
              "min_idle_days": {"type": "integer", "description": "Số ngày không bán tối thiểu, mặc định 90"},
              "annual_holding_rate_percent": {"type": "number",
                                              "description": "Giả định chi phí giữ hàng %/năm trên giá vốn, mặc định 20"},
              "limit": {"type": "integer", "description": "Số mã hiển thị, tối đa 30"}}),
         ("inventory.view", "report.view"), slow_moving_deadstock_radar),
    Tool("search_company_policy", "Tra cứu tài liệu nội bộ của công ty: quy trình nghiệp vụ ERP (tạo đơn, báo giá, giữ hàng, "
         "nhập/xuất kho, hàng trả), kiến trúc kỹ thuật, cách xử lý lỗi thường gặp, chính sách. Dùng cho câu hỏi "
         "'làm thế nào', 'vì sao lỗi', 'quy định ra sao', không dùng cho số liệu.",
         obj({"query": {"type": "string", "description": "Câu hỏi hoặc từ khóa, viết đầy đủ bằng tiếng Việt"},
              "category": {"type": "string", "enum": list(knowledge.GROUPS),
                           "description": "business = quy trình nghiệp vụ, technical = kỹ thuật, faq = lỗi thường gặp, "
                                          "policy = chính sách. Bỏ trống nếu không chắc."},
              "limit": {"type": "integer", "description": "Số đoạn trả về, tối đa 8"}}, ["query"]),
         ("ai.use",), search_company_policy),
    Tool("suggest_churn_retention", "Đề xuất danh sách khách hàng có nguy cơ rời bỏ cần chăm sóc giữ chân kèm doanh thu lịch sử và kịch bản can thiệp (gọi điện, ưu đãi, gặp trực tiếp).",
         obj({"customer_type": FILTER_PROPS["customer_type"],
              "min_historical_revenue": {"type": "number"},
              "limit": {"type": "integer"}}),
         ("customer.view", "order.view"), suggest_churn_retention),
    Tool("suggest_credit_action", "Đề xuất hành động xử lý công nợ và rủi ro tín dụng: tạm khóa đơn, chuyển sang COD, hoặc chuyển pháp chế thu hồi nợ đối với các khoản quá hạn.",
         obj({"action_type": {"type": "string", "enum": ["all", "block_orders", "escalate_legal", "reminder"]},
              "limit": {"type": "integer"}}),
         ("finance.view",), suggest_credit_action),
    # --- Nhóm 3: Actionable Copilot Tools
    Tool("procurement_fast_order",
         "Truy cứu lịch sử giá mua và phân tích nhu cầu nhập hàng theo INTERNAL CODE ĐẦY ĐỦ của sản phẩm (và mã NCC đầy đủ nếu có) để lập đơn mua nhanh.",
         obj({"sku": {"type": "string", "description": "Bắt buộc: Internal Code đầy đủ của sản phẩm cần đặt mua (ví dụ: RT38CG6584B1SV-SAM, DAIKIN-FTKF25XVMV)"},
              "supplier_code": {"type": "string", "description": "Tùy chọn: Mã Nhà Cung Cấp đầy đủ nếu muốn chỉ định đích danh (ví dụ: NCC-008)"},
              "quantity": {"type": "integer", "description": "Số lượng muốn đặt mua (nếu người dùng có nêu cụ thể)"}},
             ["sku"]),
         ("purchase.view",), procurement_fast_order),
    Tool("instant_quote_check",
         "Báo giá sỉ nhanh, tra cứu tồn khả dụng, kiểm tra chính sách chiết khấu theo phân hạng đối tác, kiểm tra hạn mức công nợ và sàn biên lợi nhuận gộp theo MÃ Internal Code ĐẦY ĐỦ và MÃ KHÁCH HÀNG ĐẦY ĐỦ.",
         obj({"sku": {"type": "string", "description": "Bắt buộc: Internal Code đầy đủ của sản phẩm cần báo giá (ví dụ: RT38CG6584B1SV-SAM, CFS-13VDM-COM)"},
              "customer_code": {"type": "string", "description": "Bắt buộc: Mã khách hàng đầy đủ để kiểm tra công nợ và áp chiết khấu phân hạng (ví dụ: DI-14998, DE-00123)"},
              "quantity": {"type": "integer", "description": "Số lượng đặt mua hoặc báo giá (mặc định 1)"},
              "custom_discount_percent": {"type": "number", "description": "Tùy chọn: Tỷ lệ chiết khấu thương lượng riêng (%) nếu muốn kiểm tra đàm phán giá"}},
             ["sku", "customer_code"]),
         ("order.view", "catalog.view"), instant_quote_check),
    # --- Nhóm 4: Bộ Tool Enterprise Mở rộng (đủ 24 Tools chuẩn MCP Roadmap)
    Tool("supplier_scorecard_evaluate", "Đánh giá xếp hạng KPI/SLA nhà cung cấp: tỷ lệ giao đúng hạn, giao đủ hàng, Lead Time và điểm SLA.",
         obj({**DATE_PROPS, "supplier": {"type": "string"}, "sort": {"type": "string", "enum": ["best", "worst"]},
              "limit": {"type": "integer"}}),
         ("purchase.view",), supplier_scorecard_evaluate),
    Tool("resolve_matching_discrepancy", "Đối soát sai lệch 3 bên PO ↔ Phiếu nhập kho GRN: phát hiện đơn mua nhận thiếu, nhận dư hoặc chưa nhập kho.",
         obj({**DATE_PROPS, "po_code": {"type": "string"}, "supplier": {"type": "string"},
              "product": FILTER_PROPS["product"], "limit": {"type": "integer"}}),
         ("purchase.view", "inventory.view"), resolve_matching_discrepancy),
    Tool("inter_warehouse_transfer_plan", "Đề xuất điều chuyển hàng liên kho giữa kho dư thừa và kho thiếu hụt cục bộ.",
         obj({"limit": {"type": "integer"}}),
         ("inventory.view",), inter_warehouse_transfer_plan),
    Tool("warehouse_slotting_rebalance", "Phân loại ABC theo tần suất xuất kho 90 ngày và khuyến nghị sắp xếp vị trí kho (Golden Zone).",
         obj({"abc_group": {"type": "string", "enum": ["all", "A", "B", "C"]}, "limit": {"type": "integer"}}),
         ("inventory.view",), warehouse_slotting_rebalance),
    Tool("cycle_count_dispatcher", "Phát hiện mã hàng có chênh lệch sổ cái hoặc biến động cao để khởi tạo lệnh kiểm kê đột xuất.",
         obj({"limit": {"type": "integer"}}),
         ("inventory.view",), cycle_count_dispatcher),
    Tool("create_sales_order_nlp", "Lên đơn bán hàng nhiều dòng sản phẩm từ câu chat tự nhiên theo MÃ KHÁCH HÀNG ĐẦY ĐỦ và danh sách INTERNAL CODE ĐẦY ĐỦ.",
         obj({"customer_code": {"type": "string", "description": "Bắt buộc: Mã khách hàng đầy đủ (ví dụ DI-14998)"},
              "items": {"type": "array", "description": "Danh sách dòng hàng [{sku, quantity, custom_discount_percent?}]",
                        "items": {"type": "object", "properties": {
                            "sku": {"type": "string"}, "quantity": {"type": "integer"},
                            "custom_discount_percent": {"type": "number"}}, "required": ["sku", "quantity"]}}},
             ["customer_code", "items"]),
         ("order.view", "catalog.view"), create_sales_order_nlp),
    Tool("suggest_accessory_bundle", "Gợi ý sản phẩm/phụ kiện bán kèm có biên lãi cao dựa trên dữ liệu mua chung đơn (Market Basket).",
         obj({"sku": {"type": "string", "description": "Bắt buộc: Internal Code đầy đủ của sản phẩm chính"},
              "limit": {"type": "integer"}}, ["sku"]),
         ("catalog.view",), suggest_accessory_bundle),
    Tool("credit_risk_precheck", "Thẩm định tín dụng và kiểm tra nợ quá hạn cho một mã khách hàng đầy đủ trước khi duyệt/xuất đơn.",
         obj({"customer_code": {"type": "string", "description": "Bắt buộc: Mã khách hàng đầy đủ"},
              "proposed_order_amount": {"type": "number", "description": "Giá trị đơn hàng dự kiến (VND)"}},
             ["customer_code"]),
         ("finance.view",), credit_risk_precheck),
    Tool("cash_flow_forecast_30d", "Dự báo dòng tiền thu công nợ và chi đơn mua PO trong 30 ngày tới theo từng tuần.",
         obj({}),
         ("finance.view", "report.view"), cash_flow_forecast_30d),
    Tool("ledger_subledger_reconcile", "Đối soát chéo Sổ cái ↔ Sổ chi tiết tồn kho (TK 156) và công nợ phải thu (TK 131).",
         obj({}),
         ("finance.view",), ledger_subledger_reconcile),
    Tool("executive_root_cause_bi", "Phân tích nguyên nhân gốc rễ biến động doanh thu và lợi nhuận gộp giữa 2 kỳ theo cơ cấu ngành hàng.",
         obj({"period_a_start": {"type": "string"}, "period_a_end": {"type": "string"},
              "period_b_start": {"type": "string"}, "period_b_end": {"type": "string"}}),
         ("report.view", "finance.view"), executive_root_cause_bi),
    Tool("eoffice_doc_summarizer_dispatch", "Tóm tắt tờ trình/hợp đồng/công văn nội bộ và đề xuất tuyến phê duyệt phù hợp trên E-Office.",
         obj({"title": {"type": "string"}, "content": {"type": "string", "description": "Nội dung văn bản cần tóm tắt"}},
             ["content"]),
         ("ai.use",), eoffice_doc_summarizer_dispatch),
]
# Mô tả phạm vi dữ liệu của từng tool, dùng để báo cho model biết người dùng KHÔNG có quyền xem gì
TOOL_SCOPE = {
    "compare_sales": "so sánh doanh số", "product_info": "danh mục sản phẩm", "product_trend": "xu hướng bán sản phẩm",
    "procurement_fast_order": "truy cứu nguồn hàng & đặt mua nhanh",
    "instant_quote_check": "báo giá sỉ & lập đơn bán hàng",
    "supplier_scorecard_evaluate": "đánh giá KPI/SLA nhà cung cấp",
    "resolve_matching_discrepancy": "đối soát sai lệch PO ↔ nhập kho",
    "inter_warehouse_transfer_plan": "đề xuất điều chuyển liên kho",
    "warehouse_slotting_rebalance": "phân loại ABC & sắp xếp vị trí kho",
    "cycle_count_dispatcher": "lệnh kiểm kê đột xuất",
    "create_sales_order_nlp": "lên đơn bán hàng nhiều dòng từ chat",
    "suggest_accessory_bundle": "gợi ý bán kèm phụ kiện",
    "credit_risk_precheck": "thẩm định tín dụng trước xuất kho",
    "cash_flow_forecast_30d": "dự báo dòng tiền 30 ngày",
    "ledger_subledger_reconcile": "đối soát sổ cái tồn kho & công nợ",
    "executive_root_cause_bi": "phân tích nguyên nhân biến động tài chính",
    "eoffice_doc_summarizer_dispatch": "tóm tắt tờ trình & tuyến duyệt E-Office",
    "sales_report": "doanh số", "inventory_status": "tồn kho", "receivables_report": "công nợ khách hàng",
    "purchase_report": "mua hàng / đơn mua", "supplier_info": "nhà cung cấp", "order_list": "đơn bán hàng",
    "customer_info": "thông tin khách hàng",
    "stock_card_trace": "thẻ kho / lịch sử nhập xuất", "purchase_price_variance_alert": "biến động giá mua",
    "demand_forecast": "dự báo doanh số ML",
    "rfm_customer_segmentation": "phân cụm khách hàng RFM",
    "credit_risk_radar": "đánh giá rủi ro tín dụng",
    "suggest_restock_plan": "kế hoạch nhập kho thông minh",
    "slow_moving_deadstock_radar": "hàng tồn chậm luân chuyển",
    "search_company_policy": "tài liệu nội bộ",
    "suggest_churn_retention": "kế hoạch giữ chân khách hàng rời bỏ",
    "suggest_credit_action": "xử lý thu hồi nợ và rủi ro tín dụng",
}
TOOL_BY_NAME = {t.name: t for t in TOOLS}


def available_tools(actor: Actor) -> list[Tool]:
    return [t for t in TOOLS if actor.can(*t.permissions)]


def run_tool(actor: Actor, name: str, args: dict) -> dict:
    connections: list[database.Connection] = []
    token = _open_connections.set(connections)
    try:
        return _run_tool(actor, name, args)
    finally:
        _open_connections.reset(token)
        for con in connections:
            con.close()


def _run_tool(actor: Actor, name: str, args: dict) -> dict:
    tool = TOOL_BY_NAME.get(name)
    if not tool:
        return {"loi": f"Không có công cụ {name}"}
    if not actor.can(*tool.permissions):
        return {"loi": "Người dùng không có quyền xem dữ liệu này", "can_quyen": list(tool.permissions)}
    try:
        return tool.handler(actor, args or {})
    except (ValueError, KeyError) as exc:
        return {"loi": f"Tham số không hợp lệ: {exc}"}
