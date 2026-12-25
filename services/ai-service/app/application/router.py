"""Tầng 07.2 — Smart Intent Router: phân luồng chitchat/rag/copilot/ml/sql siêu nhanh trước khi gọi LLM.

- Chitchat thuần túy: trả lời tức thì (< 5ms, 0 token Groq API).
- Câu hỏi chuyên biệt: chỉ gửi nhóm tool liên quan (đã lọc qua quyền RBAC của actor), giúp giảm 60-70% token
  prompt và tăng độ chính xác chọn tool.
- Câu hỏi đa ý định hoặc câu nối tiếp trong hội thoại: fallback an toàn sang toàn bộ available_tools(actor).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..domain.models import Actor
from .tools import LIVE_TOOL_NAMES, Tool, available_tools
from .tools.common import unaccent

# Định nghĩa tập tool theo từng ý định nghiệp vụ
TOOL_GROUPS: dict[str, set[str]] = {
    "rag": {"search_company_policy", "eoffice_doc_summarizer_dispatch"},
    "copilot": {
        "procurement_fast_order", "instant_quote_check", "create_sales_order_nlp",
        "suggest_restock_plan", "inter_warehouse_transfer_plan", "suggest_accessory_bundle",
        "product_info", "customer_info", "supplier_info", "quotation_list",
    },
    "ml": {
        "demand_forecast", "rfm_customer_segmentation", "credit_risk_radar",
        "slow_moving_deadstock_radar", "suggest_restock_plan", "suggest_churn_retention",
        "suggest_credit_action", "warehouse_slotting_rebalance", "cash_flow_forecast_30d",
        "executive_root_cause_bi",
    },
    "sql": {
        "sales_report", "compare_sales", "inventory_status", "product_info", "product_trend",
        "customer_info", "receivables_report", "purchase_report", "supplier_info",
        "stock_card_trace", "purchase_price_variance_alert", "order_list",
        "supplier_scorecard_evaluate", "resolve_matching_discrepancy", "cycle_count_dispatcher",
        "credit_risk_precheck", "ledger_subledger_reconcile",
    },
    # Tra cứu trực tiếp API service: việc của tôi và chứng từ
    # kèm tra tài liệu: từ khóa live hay trùng câu hỏi quy trình ("khách muốn trả lại hàng thì xử lý thế nào")
    "live": {*LIVE_TOOL_NAMES, "search_company_policy"},
}

_CHITCHAT_PATTERNS = [
    re.compile(r"^(xin\s+)?(chao|hello|hi|hey|alo|chao\s+ban|chao\s+tro\s+ly|good\s+(morning|afternoon|evening))[\s!?.]*$"),
    re.compile(r"^(cam\s+on|thank(s|\s+you)?|ok\s+cam\s+on|cam\s+on\s+ban|cam\s+on\s+nhieu)[\s!?.]*$"),
    re.compile(r"^(tam\s+biet|bye|goodbye|hen\s+gap\s+lai)[\s!?.]*$"),
    re.compile(r"^(ban\s+la\s+ai|ban\s+lam\s+duoc\s+gi|gioi\s+thieu\s+(ban\s+than|ve\s+ban))[\s!?.]*$"),
]

_INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "rag": (
        "quy trinh", "chinh sach", "quy dinh", "lam the nao", "huong dan", "vi sao loi",
        "cach xu ly", "bao hanh", "doi tra", "kien truc", "3-way", "ba ben", "tai lieu noi bo",
        "loi 409", "loi 403", "loi 401", "insufficient_stock", "huy chung tu",
        "to trinh", "e-office", "tuyen phe duyet", "tom tat van ban",
    ),
    "copilot": (
        "bao gia", "dat mua", "lap po", "tao po", "tao don", "len don", "nguon hang",
        "ke hoach nhap", "de xuat nhap", "nhap hang nhanh", "can nhap them", "sap het hang",
        "dieu chuyen kho", "lien kho", "ban kem", "phu kien", "combo",
    ),
    "ml": (
        "du bao", "forecast", "rfm", "phan cum", "phan khuc", "rui ro tin dung", "no xau",
        "roi bo", "churn", "giu chan", "ton chet", "deadstock", "ton cham", "cham luan chuyen",
        "xu ly no", "thu hoi no", "chuyen cod", "dong tien", "cash flow", "slotting", "phan loai abc",
        "nguyen nhan", "tai sao doanh thu", "tai sao loi nhuan",
    ),
    "sql": (
        "doanh thu", "doanh so", "so sanh", "ton kho", "the kho", "cong no", "tuoi no",
        "qua han", "don hang", "don ban", "don mua", "nha cung cap", "ncc", "giao tre",
        "bien dong gia", "ppv", "khach hang", "dai ly", "top ", "san pham", "xu huong",
        "scorecard", "sla", "doi soat", "sai lech", "kiem ke", "tham dinh tin dung", "so cai",
    ),
    "live": (
        "cho duyet", "can duyet", "toi duyet", "nghi phep", "ngay phep", "don phep", "phep nam", "con bao nhieu phep",
        "nghi le", "lich nghi", "cham cong", "di muon", "di tre", "tang ca", "luong cua toi", "phieu luong",
        "luong thang", "thuc linh", "thong bao", "phieu giao", "yeu cau giao", "trang thai giao", "giao hang cho", "giao hang chua",
        "giao hang den", "giao hang the nao", "cho giao hang", "kiem tra giao hang", "tinh hinh giao hang", "hoa don", "tra lai",
        "tra hang", "so quy", "quy tien mat", "so ngan hang", "tien gui ngan hang", "so tien gui", "phieu thu", "phieu chi",
        "de nghi mua", "phieu nhap", "hoi hang", "danh sach kho", "nhung kho nao", "giu cho", "nhan vien phong", "tim nhan vien", "bao nhieu nhan vien", "danh sach nhan vien",
        "phong ban", "email cua", "truong phong", "lich su gia", "doi gia",
        "quy phep", "dang ky nghi", "le quoc khanh", "phe duyet", "da duyet", "dang duyet", "chua duyet",
        "bang cong", "vang bao nhieu", "bao nhieu cong", "bao nhieu luong", "thue cua", "khach tra",
        "chung tu pt", "chung tu bt", "chung tu pc", "tra cuu chung tu", "chung tu lien quan", "phieu nhan hang",
        "may kho?", "cac kho hien", "thong tin cac kho", "kho dang hoat dong", "kho nao duoc", "giu hang",
        "thuoc phong", "lien he cua", "thay doi ra sao", "tang gia",
        "cong thang", "bao hiem va thue", "thuc nhan", "luong thuc", "phieu bt-", "phieu pt-", "phieu pc-", "thu chi",
        "gom nhung ai",
    ),
}


@dataclass(frozen=True)
class RouteDecision:
    intent: str
    tools: list[Tool]
    direct_reply: str | None = None


def _chitchat_reply(actor: Actor, normalized: str) -> str:
    first_name = (actor.name or "").split()[-1] if actor.name else "bạn"
    if any(k in normalized for k in ("cam on", "thank")):
        return f"Không có gì ạ! Nếu {first_name} cần tra cứu thêm số liệu doanh số, tồn kho, công nợ hay quy trình ERP thì cứ nhắn mình nhé."
    if any(k in normalized for k in ("tam biet", "bye", "hen gap")):
        return f"Tạm biệt {first_name}! Chúc bạn một ngày làm việc hiệu quả."
    return (
        f"Xin chào {first_name} ({actor.role_labels()})! Tôi là Trợ lý AI nội bộ của Smart ERP. "
        "Tôi có thể hỗ trợ bạn tra cứu doanh số, tồn kho, thẻ kho, công nợ, dự báo ML, tài liệu quy trình nội bộ, "
        "hoặc lập nhanh đề xuất mua hàng / báo giá sỉ theo đúng phân quyền tài khoản của bạn."
    )


def route(actor: Actor, message: str, *, has_history: bool = False) -> RouteDecision:
    """Phân luồng câu hỏi và trả về danh sách tool phù hợp (đã lọc theo quyền RBAC của actor)."""
    permitted = available_tools(actor)
    normalized = unaccent(message).strip()

    # 1. Chitchat ngắn: trả lời trực tiếp không tốn token LLM
    if len(normalized) <= 60:
        for pat in _CHITCHAT_PATTERNS:
            if pat.match(normalized):
                return RouteDecision(intent="chitchat", tools=[], direct_reply=_chitchat_reply(actor, normalized))

    # 2. Câu nối tiếp trong hội thoại đang diễn ra: giữ đủ tool để LLM không bị thiếu ngữ cảnh
    if has_history and len(normalized) < 80:
        return RouteDecision(intent="general", tools=permitted)

    # 3. Chấm điểm khớp từ khóa theo 4 nhóm nghiệp vụ
    matched_intents = [
        intent for intent, keywords in _INTENT_KEYWORDS.items()
        if any(kw in normalized for kw in keywords)
    ]

    if not matched_intents:
        # Không khớp từ khóa nào: không gửi nhóm live, để prompt đủ chỗ trong ngữ cảnh model local
        return RouteDecision(intent="general", tools=[t for t in permitted if t.name not in LIVE_TOOL_NAMES])

    # Các ý định chuyên biệt (rag, copilot, ml) ưu tiên hơn từ khóa danh từ chung của nhóm sql
    # (ví dụ: "dự báo doanh số" -> ml, "báo giá cho đại lý" -> copilot, "quy trình hủy đơn bán" -> rag)
    # Riêng "live" không lấn át "sql": "doanh thu theo hóa đơn" cần cả hai nhóm
    specific = [i for i in matched_intents if i != "sql"]
    if len(specific) == 1 and (specific[0] != "live" or len(matched_intents) == 1):
        intent = specific[0]
        subset = [t for t in permitted if t.name in TOOL_GROUPS[intent]]
        return RouteDecision(intent=intent, tools=subset or permitted)

    if len(matched_intents) == 1:
        intent = matched_intents[0]
        subset = [t for t in permitted if t.name in TOOL_GROUPS[intent]]
        return RouteDecision(intent=intent, tools=subset or permitted)

    if len(matched_intents) >= 3:
        return RouteDecision(intent="general", tools=permitted)

    # 2 nhóm chuyên biệt kết hợp (ví dụ: vừa hỏi tồn chết vừa hỏi kế hoạch nhập kho)
    combined_names = set().union(*(TOOL_GROUPS[i] for i in matched_intents))
    subset = [t for t in permitted if t.name in combined_names]
    return RouteDecision(intent="+".join(matched_intents), tools=subset or permitted)
