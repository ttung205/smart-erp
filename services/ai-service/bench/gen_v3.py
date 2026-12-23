"""Sinh dữ liệu fine-tune v3 từ CHÍNH hệ thống ERP: lược đồ 34 tool thật, system prompt thật (kiểu compact),
router thật (lọc tool theo ý định và quyền), kết quả tool thật chạy trên kho phân tích.

Chạy trong container ai-service:
  AI_PROMPT_STYLE=compact python -m bench.gen_v3 --n 1800 --out /tmp/v3.jsonl

Mỗi mẫu: {"messages": [system, user, assistant(tool_calls), tool..., assistant(trả lời)], "tools": [...]}.
Lời gọi tool do người viết kịch bản quyết định (đúng tool, đúng tham số, không bịa tham số); kết quả là kết quả thật của tool;
câu trả lời dựng bằng khuôn từ chính kết quả đó nên mọi con số đều có nguồn. Kịch bản không chỉ có "gọi tool" mà còn có:
hỏi lại khi mã rút gọn, từ chối khi thiếu quyền, câu ngoài phạm vi, tool trả lỗi, câu hỏi nhiều ý (2 tool song song).
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import random
import re
import sys
from collections import Counter
from datetime import date, timedelta

os.environ.setdefault("AI_PROMPT_STYLE", "compact")
os.environ.setdefault("SEMANTIC_CACHE_ENABLED", "false")
sys.stdout.reconfigure(encoding="utf-8")

from app.application import agent, router  # noqa: E402
from app.application.tools import TOOL_SCOPE, TOOLS, available_tools, run_tool  # noqa: E402
from app.application.tools.common import unaccent  # noqa: E402
from app.domain.models import Actor  # noqa: E402
from app.infrastructure import warehouse  # noqa: E402

AS_OF = date.fromisoformat(warehouse.read_meta().get("as_of", "2026-11-09"))
MAX_RESULT_CHARS = 7000      # mẫu có kết quả tool dài hơn bị bỏ để giữ độ dài huấn luyện vừa phải


# ================================================================== diễn viên (người hỏi)
def _actor(i, name, roles, perms):
    return Actor(990000 + i, name, f"u{i}@erp.local", roles, set(perms))


ACTORS = [
    (0.50, _actor(1, "Nguyễn Văn An", ["SUPER_ADMIN"], [])),
    (0.14, _actor(2, "Trần Thị Bích", ["SALE"], ["ai.use", "order.view", "report.view", "customer.view", "catalog.view"])),
    (0.08, _actor(3, "Lê Quang Huy", ["SALE_MANAGER"], ["ai.use", "order.view", "report.view", "customer.view",
                                                       "catalog.view", "inventory.view", "finance.view"])),
    (0.10, _actor(4, "Phạm Minh Đức", ["PURCHASE"], ["ai.use", "purchase.view", "supplier.view", "inventory.view",
                                                    "catalog.view"])),
    (0.08, _actor(5, "Hoàng Thu Hà", ["LOGISTIC"], ["ai.use", "inventory.view", "catalog.view", "purchase.view"])),
    (0.10, _actor(6, "Vũ Ngọc Lan", ["FINANCE_ACCOUNTING"], ["ai.use", "finance.view", "report.view", "order.view",
                                                             "customer.view"])),
]


def pick_actor(rng):
    return rng.choices([a for _, a in ACTORS], [w for w, _ in ACTORS])[0]


# ================================================================== thực thể thật từ kho
def _rows(sql, *a):
    con = warehouse.connect()
    try:
        return [dict(r) for r in con.execute(sql, list(a)).fetchall()]
    finally:
        con.close()


PRODUCTS = _rows("select p.sku, p.name, p.category, p.brand from dim_product p join stock k on k.product_id = p.id "
                 "where p.id in (select product_id from fact_sales group by product_id having sum(quantity) > 20) "
                 "order by rand() limit 400")
CUSTOMERS = _rows("select code, name, type, region from dim_customer where id in "
                  "(select customer_id from fact_sales group by customer_id having count(*) > 3) order by rand() limit 400")
SUPPLIERS = _rows("select code, name from dim_supplier")
CATEGORIES = [r["category"] for r in _rows("select distinct category from dim_product where category is not null")]
BRANDS = [r["brand"] for r in _rows("select brand from dim_product where brand is not null group by brand "
                                    "having count(*) >= 15 order by count(*) desc limit 14")]
REGIONS = ["Bắc", "Trung", "Nam"]
CTYPES = {"Dealer": "đại lý", "Distributor": "nhà phân phối", "Project / Business": "khách dự án", "Retail": "khách lẻ"}
CATEGORY_SAY = {c: c.lower() for c in CATEGORIES}


# ================================================================== thời gian
def month_range(y, m):
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def pick_period(rng):
    """(cách nói, start, end, omit_end) — omit_end: khoảng kết thúc đúng ngày dữ liệu thì bỏ end_date (mặc định là ngày dữ liệu)."""
    kind = rng.choices(["month", "quarter", "ytd", "this_month", "last_month", "last30", "last_n"],
                       [34, 14, 10, 12, 10, 10, 10])[0]
    if kind == "month":
        m = rng.randint(1, 10)
        s, e = month_range(2026, m)
        return rng.choice([f"tháng {m}/2026", f"tháng {m} năm 2026", f"tháng {m}"]), s, e, False
    if kind == "quarter":
        q = rng.randint(1, 3)
        s, e = month_range(2026, q * 3 - 2)[0], month_range(2026, q * 3)[1]
        return rng.choice([f"quý {q}/2026", f"quý {q} năm 2026", f"quý {q}"]), s, e, False
    if kind == "ytd":
        return rng.choice(["từ đầu năm đến nay", "từ đầu năm 2026", "cả năm nay đến giờ"]), date(2026, 1, 1), AS_OF, True
    if kind == "this_month":
        return "tháng này", date(AS_OF.year, AS_OF.month, 1), AS_OF, True
    if kind == "last_month":
        s, e = month_range(2026, AS_OF.month - 1)
        return "tháng trước", s, e, False
    if kind == "last30":
        return rng.choice(["30 ngày qua", "30 ngày gần đây", "một tháng gần đây"]), AS_OF - timedelta(days=29), AS_OF, True
    n = rng.choice([7, 14, 60, 90])
    return f"{n} ngày qua", AS_OF - timedelta(days=n - 1), AS_OF, True


def dates(start, end, omit_end, rng=None, name=("start_date", "end_date")):
    d = {name[0]: start.isoformat()}
    if not omit_end:
        d[name[1]] = end.isoformat()
    elif start != AS_OF - timedelta(days=29):
        d[name[1]] = end.isoformat() if (rng and rng.random() < 0.4) else None
        if d[name[1]] is None:
            del d[name[1]]
    return d


def default_30(start, end):
    return end == AS_OF and start == AS_OF - timedelta(days=29)


# ================================================================== diễn đạt
def noisy(q, rng):
    r = rng.random()
    if r < 0.14:
        return unaccent(q)
    if r < 0.24:
        return q.lower()
    if r < 0.30:
        return q.rstrip("?") + " nhé"
    if r < 0.36:
        return rng.choice(["Cho mình hỏi, ", "Anh ơi, ", "Em cần biết: ", "Bạn ơi "]) + q[0].lower() + q[1:]
    return q


def short_code(sku, rng):
    """Mã rút gọn như người dùng hay gõ: bỏ hậu tố hãng, bỏ gạch ngang, hoặc chỉ lấy phần model."""
    parts = sku.split("-")
    mode = rng.choice(["nodash", "model", "lower_nodash"])
    base = parts[0] if len(parts) > 1 else sku
    if mode == "model" and len(parts) > 1:
        return " ".join(parts[:2]).lower()
    s = base.replace("-", "")
    return s.lower() if mode == "lower_nodash" else s


# ================================================================== dựng câu trả lời từ kết quả tool
LABEL = {"doanh_thu": "Doanh thu", "loi_nhuan_gop_uoc_tinh": "Lợi nhuận gộp ước tính", "bien_lai_gop": "Biên lãi gộp",
         "so_luong": "Số lượng", "so_don": "Số đơn", "so_khach": "Số khách", "tong_cong_no": "Tổng công nợ phải thu",
         "qua_han": "Quá hạn", "so_khach_con_no": "Số khách còn nợ", "ty_trong": "Tỷ trọng", "nhom": "Nhóm"}


LABEL.update({
    "ten": "Tên", "sku": "Mã SP", "ma": "Mã", "loai": "Loại", "nganh": "Ngành", "ky_truoc": "Kỳ trước", "ky_sau": "Kỳ sau",
    "trang_thai": "Trạng thái", "ncc": "NCC", "ton_thuc_te": "Tồn thực tế", "du_kien_ve": "Dự kiến về", "ban_90_ngay": "Bán 90 ngày",
    "ban_gan_nhat": "Bán gần nhất", "tinh": "Tỉnh", "kha_dung": "Khả dụng", "thang": "Tháng", "tang_giam": "Tăng/giảm",
    "sl_ky_truoc": "SL kỳ trước", "sl_ky_sau": "SL kỳ sau", "ban_30_ngay": "Bán 30 ngày", "so_ngay_du_ban": "Số ngày đủ bán",
    "dang_ve": "Đang về", "gia_tri_ton": "Giá trị tồn", "khach": "Khách", "sdt": "SĐT", "nguon": "Nguồn", "tieu_de": "Tiêu đề",
    "che_do": "Chế độ", "ket_qua": "Kết quả", "ngay_mua_gan_nhat": "Mua gần nhất", "ngay": "Ngày", "ton_kha_dung": "Tồn khả dụng",
    "gia_niem_yet": "Giá niêm yết", "vung": "Miền", "doanh_thu_12_thang": "Doanh thu 12 tháng", "so_ket_qua": "Số kết quả",
    "con_no": "Còn nợ", "qua_han_lau_nhat_ngay": "Quá hạn lâu nhất (ngày)", "so_hoa_don": "Số hóa đơn", "han_muc_cong_no": "Hạn mức công nợ",
    "cong_no": "Công nợ", "so_ngay_chua_mua": "Số ngày chưa mua", "von_ua_dong": "Vốn ứ đọng", "so_ma_thoa_dieu_kien": "Số mã thỏa điều kiện",
    "tong_gia_tri_ton_kho_pham_vi_loc": "Tổng giá trị tồn (phạm vi lọc)", "gia_tri_ton_cua_nhom_nay": "Giá trị tồn của nhóm này",
    "gia_tri": "Giá trị", "tang_giam_ky_sau_so_ky_truoc": "Tăng/giảm kỳ sau so kỳ trước", "hang": "Hãng", "gia_von": "Giá vốn",
    "so_po": "Số PO", "gia_tri_gom_vat": "Giá trị gồm VAT", "nv_kinh_doanh": "NV kinh doanh", "da_giao": "Đã giao", "han_muc": "Hạn mức",
    "ma_khach": "Mã khách", "ten_khach": "Tên khách", "po": "PO", "ngay_dat": "Ngày đặt", "khach_hang": "Khách hàng", "phan_hang": "Phân hạng",
    "no_qua_han": "Nợ quá hạn", "nguoi_duyet": "Người duyệt", "tuan": "Tuần", "dong_tien_vao_du_kien": "Thu dự kiến",
    "dong_tien_ra_du_kien": "Chi dự kiến", "dong_tien_rong": "Dòng tiền ròng", "gia_tri_mua": "Giá trị mua",
    "lead_time_tb_ngay": "Lead time TB (ngày)", "so_doan": "Số đoạn", "chi_phi_giu_hang_uoc_tinh": "Chi phí giữ hàng ước tính",
    "so_luong_chua_ve": "SL chưa về", "so_dong": "Số dòng", "so_chung_tu": "Số chứng từ", "nhap": "Nhập", "xuat": "Xuất",
    "ton_dau_ky": "Tồn đầu kỳ", "nhap_trong_ky": "Nhập trong kỳ", "xuat_trong_ky": "Xuất trong kỳ", "ton_cuoi_ky": "Tồn cuối kỳ",
    "so_phat_sinh": "Số phát sinh", "nhom_abc": "Nhóm ABC", "so_lan_xuat_90_ngay": "Số lần xuất 90 ngày", "ty_le_giao_tre": "Tỷ lệ giao trễ",
    "ton_toi_thieu": "Tồn tối thiểu", "tong_quan": "Tổng quan", "nguong": "Ngưỡng", "chieu": "Chiều", "so_canh_bao": "Số cảnh báo",
    "ky_nay": "Kỳ này", "ky_truoc_": "Kỳ trước", "doanh_thu_ky_truoc": "Doanh thu kỳ trước", "doanh_thu_ky_nay": "Doanh thu kỳ này",
    "chenh_lech_doanh_thu": "Chênh lệch doanh thu", "chenh_lech_loi_nhuan": "Chênh lệch lợi nhuận", "ket_luan_nguyen_nhan": "Kết luận nguyên nhân",
    "ty_le_giao_dung_han": "Tỷ lệ giao đúng hạn", "ty_le_giao_du_hang": "Tỷ lệ giao đủ hàng", "diem_sla": "Điểm SLA", "xep_hang": "Xếp hạng",
    "so_ncc_danh_gia": "Số NCC đánh giá", "tong_khach_hang": "Tổng khách hàng", "ten_cum": "Cụm", "so_luong_khach": "Số khách",
    "tong_doanh_thu_cum": "Tổng doanh thu cụm", "chu_ky": "Chu kỳ", "tong_thu_du_kien_30_ngay": "Tổng thu dự kiến 30 ngày",
    "tong_chi_po_du_kien_30_ngay": "Tổng chi PO dự kiến 30 ngày", "dong_tien_rong_30_ngay": "Dòng tiền ròng 30 ngày",
    "cong_no_qua_han_can_thu_hoi_bo_sung": "Công nợ quá hạn cần thu bổ sung", "theo_tuan": "Theo tuần", "thuong_hieu": "Thương hiệu",
    "toc_do_ban_ngay": "Tốc độ bán/ngày", "so_ngay_ton_dap_ung": "Số ngày tồn đáp ứng", "so_luong_khuyen_nghi_nhap": "SL khuyến nghị nhập",
    "muc_do_cap_bach": "Mức cấp bách", "tong_so_ma_can_nhap": "Tổng số mã cần nhập", "tong_chi_phi_uoc_tinh": "Tổng chi phí ước tính",
    "muc_tieu_du_tru_ngay": "Mục tiêu dự trữ (ngày)", "tong_du_bao_30_ngay": "Tổng dự báo 30 ngày", "binh_quan_ngay": "Bình quân ngày",
    "tong_quy_4_uoc_tinh": "Tổng quý 4 ước tính", "so_ma_ton_cham": "Số mã tồn chậm", "ty_trong_tren_tong_ton": "Tỷ trọng trên tổng tồn",
    "so_khoan_can_xu_ly": "Số khoản cần xử lý", "so_ma_can_kiem_ke": "Số mã cần kiểm kê", "so_dong_sai_lech": "Số dòng sai lệch",
    "tong_gia_tri_chenh_lech_vnd": "Tổng giá trị chênh lệch (VND)", "so_de_xuat": "Số đề xuất", "tong_khach_nguy_co_trong_cum": "Số khách nguy cơ trong cụm",
    "doanh_thu_bi_anh_huong": "Doanh thu bị ảnh hưởng", "so_khach_loc_duoc": "Số khách lọc được", "phan_loai_rui_ro": "Phân loại rủi ro",
    "muc_do_rui_ro": "Mức độ rủi ro", "so_ngay_qua_han": "Số ngày quá hạn", "so_tien_no": "Số tiền nợ", "hanh_dong_de_xuat": "Hành động đề xuất",
    "ten_ncc": "Tên NCC", "ma_ncc": "Mã NCC", "ton_hien_tai": "Tồn hiện tại", "don_gia": "Đơn giá", "thanh_tien": "Thành tiền",
    "chiet_khau": "Chiết khấu", "bien_lai": "Biên lãi", "ty_le": "Tỷ lệ", "ton_sau_tai_kho": "Tồn sau", "nguoi_thuc_hien": "Người thực hiện",
    "doanh_thu_lich_su": "Doanh thu lịch sử", "ngay_den_han": "Ngày đến hạn", "so_tien_con_no": "Số tiền còn nợ", "kho": "Kho",
    "vi_tri_khuyen_nghi": "Vị trí khuyến nghị", "so_ngay_khong_ban": "Số ngày không bán", "nhom_tuoi_ton": "Nhóm tuổi tồn",
    "ten_san_pham": "Tên sản phẩm", "san_pham": "Sản phẩm", "ten_sp": "Tên SP", "so_luong_yeu_cau": "SL yêu cầu", "chenh_lech": "Chênh lệch",
    "loai_sai_lech": "Loại sai lệch", "sl_dat_po": "SL đặt PO", "sl_thuc_nhan_grn": "SL thực nhận GRN", "ton_kho_thuc_te": "Tồn thực tế",
    "tinh_trang_kho": "Tình trạng kho", "ngay_ve_du_kien": "Ngày về dự kiến", "ngay_du_lieu": "Ngày dữ liệu",
})


def label(k):
    return LABEL.get(k, k.replace("_", " ").capitalize())


def cell(v):
    s = str(v).replace("|", "/").replace("\n", " ")
    return s if len(s) <= 70 else s[:67] + "…"


def table(rows, max_rows=7, max_cols=5):
    rows = [r for r in rows if isinstance(r, dict)][:max_rows]
    if not rows:
        return ""
    cols = [k for k, v in rows[0].items() if not isinstance(v, (dict, list)) and v is not None][:max_cols]
    if not cols:
        return ""
    out = ["| " + " | ".join(label(c) for c in cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(cell(r.get(c, "")) for c in cols) + " |")
    return "\n".join(out)


SKIP_KEYS = {"ghi_chu", "ngay_du_lieu", "ky", "theo", "phuong_phap", "mo_hinh", "action_schema", "quyen_tao_lenh_kiem_ke",
             "du_lieu_du_bao_mau", "dong_loi"}
TAIL = {
    "suggest_restock_plan": "Giao diện hiển thị thẻ gom theo nhà cung cấp để bạn lập PO nháp; mình chưa tạo đơn nào.",
    "cycle_count_dispatcher": "Đây là danh sách mã nên ưu tiên kiểm kê; mình chưa tạo lệnh kiểm kê nào.",
    "suggest_credit_action": "Đây chỉ là đề xuất xử lý; chưa có thay đổi nào được ghi vào hệ thống.",
    "suggest_churn_retention": "Đây là đề xuất chăm sóc; chưa có hành động nào được thực hiện.",
}


def generic(name, res):
    ky = res.get("ky") or res.get("ngay_du_lieu") or res.get("chu_ky")
    lines = [f"**{TOOL_SCOPE.get(name, name).capitalize()}**" + (f" — {ky}" if ky else "")]
    for k, v in res.items():
        if k in SKIP_KEYS or isinstance(v, (list, bool)) or v in (None, ""):
            continue
        if isinstance(v, dict):
            for k2, v2 in list(v.items())[:8]:
                if not isinstance(v2, (dict, list)) and v2 not in (None, ""):
                    lines.append(f"- {label(k2)}: {v2}")
        elif not (isinstance(v, str) and len(v) > 160):
            lines.append(f"- {label(k)}: {v}")
        if len(lines) > 10:
            break
    for k, v in res.items():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            t = table(v)
            if t:
                lines += ["", t]
            break
    note = res.get("ghi_chu")
    if isinstance(note, str) and len(note) <= 170:
        lines += ["", f"_Lưu ý: {note}_"]
    if name in TAIL:
        lines += ["", TAIL[name]]
    return "\n".join(lines)


def render(name, args, res, rng):
    try:
        return _render(name, args, res, rng)
    except (KeyError, TypeError, IndexError):
        return generic(name, res)


def _render(name, args, res, rng):
    if "loi" in res:
        if res.get("goi_y"):
            gy = res["goi_y"]
            items = "\n".join(f"- {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for x in gy[:5])
            return f"Mình chưa tìm thấy đúng Internal Code đó. Các mã gần giống:\n{items}\n\nBạn cho mình Internal Code đầy đủ chính xác nhé."
        return f"Công cụ báo lỗi: {res['loi']}. Bạn kiểm tra lại thông tin giúp mình nhé."
    if name == "sales_report":
        t = res["tong"]
        head = (f"Kỳ {res['ky']}: doanh thu trước VAT **{t['doanh_thu']}**, lợi nhuận gộp ước tính {t['loi_nhuan_gop_uoc_tinh']} "
                f"(biên {t['bien_lai_gop']}), {t['so_don']} đơn, {t['so_khach']} khách, {t['so_luong']} sản phẩm.")
        if res.get("theo") not in (None, "none") and res.get("dong"):
            return head + "\n\n" + table(res["dong"], 8)
        return head
    if name == "compare_sales":
        t = res["tong"]
        return (f"So sánh doanh thu: {res['ky_truoc']} đạt {t['ky_truoc']}, {res['ky_sau']} đạt {t['ky_sau']}; "
                f"kỳ sau {t['tang_giam_ky_sau_so_ky_truoc']} so với kỳ trước."
                + (("\n\n" + table(res["dong"], 8)) if len(res.get("dong") or []) > 1 else ""))
    if name == "receivables_report":
        return (f"Tại ngày {res['ngay_du_lieu']}: tổng công nợ phải thu **{res['tong_cong_no']}**, trong đó quá hạn **{res['qua_han']}** "
                f"({res['so_khach_con_no']} khách còn nợ).\n\n" + table(res["dong"], 7))
    if name == "search_company_policy":
        if not res.get("so_doan"):
            return "Mình không tìm thấy nội dung này trong tài liệu nội bộ, nên không thể trả lời để tránh nói sai quy định."
        d = res["doan"][0]
        text = d["noi_dung"].split("\n", 1)[-1].strip()
        text = re.sub(r"\s+", " ", text)[:380]
        warn = "" if d.get("da_duyet") else "\n\n⚠️ Nội dung này chưa được xác nhận chính thức."
        return f"Theo tài liệu nội bộ ({d['tieu_de']}): {text}{warn}\n\nNguồn: {d['nguon']}"
    if name == "create_sales_order_nlp":
        k = res.get("khach_hang", {})
        return (f"Mình đã soạn đơn bán nháp cho **{k.get('ma')}** ({k.get('ten')}): tạm tính {res.get('tam_tinh')}, "
                f"VAT {res.get('thue_vat_8_pct')}, tổng thanh toán **{res.get('tong_thanh_toan')}**. Tồn kho "
                f"{'đủ' if res.get('du_ton_kho') else 'KHÔNG đủ'}, biên lãi {res.get('trang_thai_bien_lai')}. "
                "Mình chưa tạo chứng từ nào; hãy kiểm tra Thẻ tương tác bên dưới và bấm xác nhận nếu đồng ý.")
    return generic(name, res)


# ================================================================== kịch bản
class Skip(Exception):
    pass


def call(name, **args):
    return (name, {k: v for k, v in args.items() if v not in (None, "")})


def prod_phrase(p, rng):
    return rng.choice([p["name"], p["sku"], f"{CATEGORY_SAY.get(p['category'], '')} {p['brand']}".strip()])


SCEN: list[tuple[float, callable]] = []


def scen(weight):
    def deco(fn):
        SCEN.append((weight, fn))
        return fn
    return deco


# --- bán hàng
@scen(5)
def s_sales_total(rng):
    pt, s, e, om = pick_period(rng)
    q = rng.choice([f"Doanh thu {pt} là bao nhiêu?", f"{pt.capitalize()} bán được bao nhiêu tiền?",
                    f"Cho mình số doanh thu {pt}", f"Doanh số {pt} thế nào?"])
    a = {} if default_30(s, e) else dates(s, e, om, rng)
    return q, [call("sales_report", **a)]


@scen(2)
def s_sales_orders(rng):
    pt, s, e, om = pick_period(rng)
    q = rng.choice([f"{pt.capitalize()} có bao nhiêu đơn hàng và bao nhiêu khách mua?", f"Số đơn và số khách {pt}?"])
    a = {} if default_30(s, e) else dates(s, e, om, rng)
    return q, [call("sales_report", **a)]


@scen(2)
def s_sales_profit(rng):
    pt, s, e, om = pick_period(rng)
    q = rng.choice([f"Doanh thu và lợi nhuận gộp {pt}?", f"Lãi gộp {pt} bao nhiêu, biên bao nhiêu phần trăm?"])
    a = {} if default_30(s, e) else dates(s, e, om, rng)
    return q, [call("sales_report", **a)]


@scen(6)
def s_sales_group(rng):
    pt, s, e, om = pick_period(rng)
    g, say = rng.choice([("category", "ngành hàng"), ("brand", "thương hiệu"), ("customer_type", "loại khách hàng"),
                         ("region", "miền"), ("salesperson", "nhân viên kinh doanh"), ("province", "tỉnh")])
    q = rng.choice([f"Doanh thu {pt} chia theo {say}?", f"Doanh thu {pt} theo {say} như thế nào?",
                    f"Cho xem doanh thu {say} {pt}"])
    top = rng.choice([None, None, 5, 10]) if g in ("salesperson", "province", "brand") else None
    if top:
        q = q.replace("chia theo", f"top {top}").replace("theo", f"top {top} theo") if False else q + f" (top {top})"
    a = {**({} if default_30(s, e) else dates(s, e, om, rng)), "group_by": g, "top_n": top}
    return q, [call("sales_report", **a)]


@scen(5)
def s_sales_top(rng):
    pt, s, e, om = pick_period(rng)
    n = rng.choice([3, 5, 10])
    kind, g = rng.choice([("sản phẩm bán chạy nhất", "product"), ("khách hàng có doanh thu cao nhất", "customer"),
                          ("khách mua nhiều nhất", "customer"), ("mặt hàng doanh thu cao nhất", "product")])
    q = rng.choice([f"Top {n} {kind} {pt}?", f"{pt.capitalize()}: {n} {kind} là gì?", f"Cho mình top {n} {kind} {pt}"])
    a = {**({} if default_30(s, e) else dates(s, e, om, rng)), "group_by": g, "top_n": n}
    return q, [call("sales_report", **a)]


@scen(4)
def s_sales_trend(rng):
    pt, s, e, om = pick_period(rng)
    q = rng.choice(["Doanh thu từng tháng từ đầu năm đến nay?", "Xem doanh thu theo tháng của năm nay",
                    "Cho mình biểu đồ doanh thu các tháng trong năm 2026"])
    return q, [call("sales_report", start_date="2026-01-01", group_by="month")]


@scen(5)
def s_sales_filter(rng):
    pt, s, e, om = pick_period(rng)
    kind = rng.choice(["category", "brand", "region", "customer_type"])
    if kind == "category":
        v = rng.choice(CATEGORIES)
        say = f"ngành {v.lower()}"
    elif kind == "brand":
        v = rng.choice(BRANDS)
        say = f"hãng {v}"
    elif kind == "region":
        v = rng.choice(REGIONS)
        say = f"miền {v}"
    else:
        v, vn = rng.choice(list(CTYPES.items()))
        say = f"nhóm {vn}"
    q = rng.choice([f"Doanh thu {say} {pt}?", f"{say.capitalize()} {pt} bán được bao nhiêu?"])
    a = {**({} if default_30(s, e) else dates(s, e, om, rng)), kind: v}
    return q, [call("sales_report", **a)]


@scen(6)
def s_compare(rng):
    kind = rng.choice(["m", "m", "q", "tm"])
    if kind == "m":
        m1 = rng.randint(2, 10)
        m0 = m1 - 1
        (s1, e1), (s0, e0) = month_range(2026, m1), month_range(2026, m0)
        q = rng.choice([f"So sánh doanh thu tháng {m1} với tháng {m0}/2026", f"Doanh thu tháng {m1} tăng hay giảm so với tháng {m0}?",
                        f"Tháng {m1} so với tháng {m0} doanh thu thế nào?"])
    elif kind == "q":
        q1 = rng.randint(2, 3)
        (s1, e1), (s0, e0) = ((month_range(2026, q1 * 3 - 2)[0], month_range(2026, q1 * 3)[1]),
                              (month_range(2026, q1 * 3 - 5)[0], month_range(2026, q1 * 3 - 3)[1]))
        q = f"So sánh doanh thu quý {q1} với quý {q1 - 1} năm 2026"
    else:
        s1, e1 = date(2026, 11, 1), AS_OF
        s0, e0 = date(2026, 10, 1), date(2026, 10, 9)
        q = "So sánh doanh thu tháng này với cùng kỳ tháng trước (đến ngày 9)"
    g = rng.choice([None, None, None, "category", "brand", "customer_type"])
    gs = {"category": "theo ngành hàng", "brand": "theo thương hiệu", "customer_type": "theo loại khách"}.get(g)
    if gs:
        q += f", {gs}"
    return q, [call("compare_sales", period_a_start=s1.isoformat(), period_a_end=e1.isoformat(),
                    period_b_start=s0.isoformat(), period_b_end=e0.isoformat(), group_by=g,
                    top_n=5 if g else None)]


@scen(2)
def s_root_cause(rng):
    m1 = rng.randint(3, 10)
    (s1, e1), (s0, e0) = month_range(2026, m1), month_range(2026, m1 - 1)
    q = rng.choice([f"Vì sao doanh thu tháng {m1} biến động so với tháng {m1 - 1}?",
                    f"Phân tích nguyên nhân doanh thu và lợi nhuận tháng {m1} so với tháng {m1 - 1}"])
    return q, [call("executive_root_cause_bi", period_a_start=s0.isoformat(), period_a_end=e0.isoformat(),
                    period_b_start=s1.isoformat(), period_b_end=e1.isoformat())]


@scen(3)
def s_order_list(rng):
    pt, s, e, om = pick_period(rng)
    st = rng.choice([None, "PENDING_APPROVAL", "APPROVED", "COMPLETED", "CANCELLED"])
    say = {None: "đơn bán", "PENDING_APPROVAL": "đơn bán đang chờ duyệt", "APPROVED": "đơn bán đã duyệt",
           "COMPLETED": "đơn bán đã hoàn tất", "CANCELLED": "đơn bán đã hủy"}[st]
    q = rng.choice([f"Liệt kê {say} {pt}", f"Cho mình xem {say} {pt}"])
    return q, [call("order_list", **{**({} if default_30(s, e) else dates(s, e, om, rng)), "status": st, "limit": 10})]


@scen(3)
def s_order_customer(rng):
    c = rng.choice(CUSTOMERS)
    q = rng.choice([f"Các đơn bán gần đây của khách {c['code']}?", f"Khách {c['name']} mua những đơn nào gần đây?"])
    return q, [call("order_list", customer=c["code"] if "code" in q else c["name"], limit=10)]


# --- kho
@scen(5)
def s_inv_mode(rng):
    mode, qs = rng.choice([
        ("out_of_stock", ["Hiện có bao nhiêu mã hàng đã hết hàng?", "Những mã nào đang hết hàng?", "Liệt kê hàng hết tồn"]),
        ("low_stock", ["Mã nào sắp hết hàng (dưới mức tồn tối thiểu)?", "Hàng nào tồn thấp cần chú ý?"]),
        ("overstock", ["Mã nào đang tồn quá nhiều?", "Hàng tồn dư nhiều nhất là gì?"]),
        ("slow_moving", ["Danh sách hàng bán chậm?", "Mã nào bán chậm, tồn lâu?"])])
    cat = rng.choice([None, None, rng.choice(CATEGORIES)])
    q = rng.choice(qs) + (f" Chỉ ngành {cat.lower()}." if cat else "")
    return q, [call("inventory_status", mode=mode, category=cat, limit=10)]


@scen(5)
def s_inv_product(rng):
    p = rng.choice(PRODUCTS)
    ph = prod_phrase(p, rng)
    q = rng.choice([f"Tồn kho {ph} còn bao nhiêu?", f"{ph} còn hàng không?", f"Kiểm tra tồn {ph}"])
    return q, [call("inventory_status", mode="all", product=p["name"] if ph == p["name"] else ph, limit=5)]


@scen(4)
def s_product_info(rng):
    p = rng.choice(PRODUCTS)
    ph = p["name"] if rng.random() < 0.6 else f"{p['category'].lower()} {p['brand']}"
    q = rng.choice([f"Giá niêm yết {ph} là bao nhiêu?", f"Tra cứu sản phẩm {ph}", f"Cho mình thông tin {ph}"])
    return q, [call("product_info", query=ph, limit=5)]


@scen(3)
def s_product_trend(rng):
    p = rng.choice(PRODUCTS)
    q = rng.choice([f"Xu hướng bán {p['name']} theo tháng?", f"{p['sku']} bán thế nào các tháng gần đây?"])
    return q, [call("product_trend", product=p["sku"] if p["sku"] in q else p["name"])]


@scen(4)
def s_stock_card(rng):
    p = rng.choice(PRODUCTS)
    pt, s, e, om = pick_period(rng)
    q = rng.choice([f"Cho tôi thẻ kho của mã {p['sku']} {pt}", f"Thẻ kho {p['sku']} {pt}", f"Nhập xuất tồn {p['sku']} {pt}"])
    a = {"sku": p["sku"]}
    if not default_30(s, e):
        a.update(dates(s, e, om, rng))
    return q, [call("stock_card_trace", **a)]


@scen(2)
def s_slow_radar(rng):
    cat = rng.choice([None, rng.choice(CATEGORIES)])
    days = rng.choice([None, 120, 180])
    q = rng.choice(["Hàng tồn chết đang ứ đọng bao nhiêu vốn?", "Phân tích tồn chậm luân chuyển và chi phí giữ hàng"])
    if days:
        q = f"Hàng không bán được trên {days} ngày, ứ đọng bao nhiêu vốn?"
    if cat:
        q += f" Ngành {cat.lower()}."
    return q, [call("slow_moving_deadstock_radar", category=cat, min_idle_days=days, limit=10)]


@scen(3)
def s_restock(rng):
    urg = rng.choice(["urgent", "all", None])
    cat = rng.choice([None, None, rng.choice(CATEGORIES)])
    q = rng.choice(["Đề xuất kế hoạch nhập kho", "Mã nào cần nhập thêm gấp?", "Lập kế hoạch nhập hàng cho các mã sắp hết"])
    if cat:
        q += f" ngành {cat.lower()}"
    return q, [call("suggest_restock_plan", urgency=urg if urg == "urgent" and "gấp" in q else None, category=cat, limit=10)]


@scen(1.5)
def s_transfer(rng):
    return rng.choice(["Đề xuất điều chuyển hàng giữa các kho", "Có cần điều chuyển liên kho không?"]), \
        [call("inter_warehouse_transfer_plan", limit=10)]


@scen(1.5)
def s_slotting(rng):
    g = rng.choice([None, "A", "C"])
    q = "Phân loại ABC theo tần suất xuất kho" if not g else f"Cho mình các mã nhóm {g} theo phân loại ABC kho"
    return q, [call("warehouse_slotting_rebalance", abc_group=g, limit=10)]


@scen(1.5)
def s_cycle(rng):
    return rng.choice(["Mã nào cần kiểm kê đột xuất?", "Có mã nào chênh lệch sổ cái cần kiểm kê không?"]), \
        [call("cycle_count_dispatcher", limit=10)]


# --- khách hàng / công nợ
@scen(4)
def s_customer_lookup(rng):
    c = rng.choice(CUSTOMERS)
    q = rng.choice([f"Thông tin khách hàng {c['code']}", f"Tra cứu khách {c['name']}", f"Khách {c['code']} mua bao nhiêu 12 tháng qua?"])
    return q, [call("customer_info", query=c["code"] if c["code"] in q else c["name"], limit=3)]


@scen(3)
def s_customer_list(rng):
    ct, ctv = rng.choice(list(CTYPES.items()))
    reg = rng.choice([None, rng.choice(REGIONS)])
    srt = rng.choice(["revenue", "inactive"])
    q = (f"Top {ctv} có doanh thu cao nhất" if srt == "revenue" else f"{ctv.capitalize()} lâu không mua hàng") \
        + (f" ở miền {reg}" if reg else "")
    return q + "?", [call("customer_info", customer_type=ct, region=reg, sort=srt, limit=5)]


@scen(5)
def s_receivables(rng):
    mode, qs = rng.choice([
        (None, ["Tổng công nợ phải thu hiện tại là bao nhiêu và quá hạn bao nhiêu?", "Công nợ phải thu hiện nay?"]),
        ("top_debtors", ["Top 5 khách còn nợ nhiều nhất?", "Ai đang nợ chúng ta nhiều nhất?"]),
        ("overdue", ["Khách nào đang nợ quá hạn?", "Liệt kê công nợ quá hạn"]),
        ("aging", ["Tuổi nợ công nợ phải thu như thế nào?", "Phân tích tuổi nợ"])])
    ct = rng.choice([None, None, None, list(CTYPES)[rng.randint(0, 3)]])
    q = rng.choice(qs)
    if ct:
        q = q.rstrip("?") + f" của nhóm {CTYPES[ct]}?"
    return q, [call("receivables_report", mode=mode, customer_type=ct, top_n=5 if mode == "top_debtors" else None)]


@scen(2)
def s_receivable_customer(rng):
    c = rng.choice(CUSTOMERS)
    return f"Khách {c['code']} đang nợ bao nhiêu?", [call("receivables_report", mode="top_debtors", customer=c["code"])]


@scen(3)
def s_credit_radar(rng):
    lv = rng.choice(["HIGH", None, "MEDIUM"])
    q = {"HIGH": "Khách nào có rủi ro tín dụng cao?", None: "Đánh giá rủi ro tín dụng và công nợ quá hạn",
         "MEDIUM": "Cho mình danh sách khách rủi ro tín dụng mức trung bình"}[lv]
    return q, [call("credit_risk_radar", risk_level=lv, limit=5)]


@scen(2)
def s_credit_action(rng):
    act = rng.choice([None, "block_orders", "escalate_legal", "reminder"])
    q = {None: "Nên xử lý các khoản nợ quá hạn thế nào?", "block_orders": "Khách nào nên tạm khóa đơn vì nợ quá hạn?",
         "escalate_legal": "Khoản nợ nào nên chuyển pháp chế thu hồi?", "reminder": "Khách nào cần nhắc nợ?"}[act]
    return q, [call("suggest_credit_action", action_type=act, limit=5)]


@scen(2)
def s_precheck(rng):
    c = rng.choice(CUSTOMERS)
    amt = rng.choice([None, 200_000_000, 500_000_000, 1_000_000_000])
    q = f"Thẩm định tín dụng khách {c['code']} trước khi duyệt đơn" + (f" trị giá {amt // 1_000_000} triệu" if amt else "")
    return q, [call("credit_risk_precheck", customer_code=c["code"], proposed_order_amount=amt)]


@scen(2)
def s_cashflow(rng):
    return rng.choice(["Dự báo dòng tiền 30 ngày tới", "Dòng tiền thu chi 30 ngày tới thế nào?"]), [call("cash_flow_forecast_30d")]


@scen(1.5)
def s_ledger(rng):
    return rng.choice(["Đối soát sổ cái với sổ chi tiết tồn kho và công nợ", "Sổ cái TK 156 và 131 có khớp sổ chi tiết không?"]), \
        [call("ledger_subledger_reconcile")]


@scen(2)
def s_rfm(rng):
    cl = rng.choice([None, "vip", "at_risk", "loyal", "potential"])
    q = {None: "Phân cụm khách hàng RFM", "vip": "Nhóm khách VIP theo RFM gồm những ai?", "at_risk": "Nhóm khách có nguy cơ (At-Risk) theo RFM?",
         "loyal": "Khách trung thành theo phân cụm RFM?", "potential": "Khách tiềm năng theo RFM?"}[cl]
    return q, [call("rfm_customer_segmentation", cluster=cl, limit_sample=5)]


@scen(2)
def s_churn(rng):
    ct = rng.choice([None, "Dealer", "Distributor"])
    q = "Khách nào có nguy cơ rời bỏ cần chăm sóc giữ chân?" + (f" Chỉ {CTYPES[ct]}." if ct else "")
    return q, [call("suggest_churn_retention", customer_type=ct, limit=5)]


@scen(3)
def s_forecast(rng):
    mode = rng.choice(["daily", "monthly"])
    q = "Dự báo doanh thu 30 ngày tới" if mode == "daily" else "Dự báo doanh thu theo tháng cho quý IV"
    return q, [call("demand_forecast", mode=mode)]


# --- mua hàng
@scen(4)
def s_purchase(rng):
    mode, qs = rng.choice([
        ("open_orders", ["Có những đơn mua nào đang mở?", "Danh sách PO đang chờ hàng về"]),
        ("late_orders", ["Có đơn mua nào đang giao trễ không?", "PO nào trễ hạn?"]),
        ("supplier_performance", ["Nhà cung cấp nào giao trễ nhiều nhất?", "Hiệu quả các nhà cung cấp thế nào?"])])
    srt = "late_rate" if "trễ nhiều nhất" in qs[0] and mode == "supplier_performance" and False else None
    q = rng.choice(qs)
    if mode == "supplier_performance" and "trễ nhiều" in q:
        srt = "late_rate"
    return q, [call("purchase_report", mode=mode, sort=srt, limit=5)]


@scen(2.5)
def s_supplier(rng):
    sp = rng.choice(SUPPLIERS)
    key = sp["code"] if rng.random() < 0.5 else sp["name"].split(" ")[0]
    return rng.choice([f"Thông tin nhà cung cấp {key}", f"Điều khoản thanh toán của {key}?"]), \
        [call("supplier_info", query=key, limit=3)]


@scen(2.5)
def s_scorecard(rng):
    srt = rng.choice(["best", "worst"])
    q = "Nhà cung cấp nào có điểm SLA tốt nhất?" if srt == "best" else "Xếp hạng NCC kém nhất về giao hàng đúng hạn"
    return q, [call("supplier_scorecard_evaluate", sort=srt, limit=5)]


@scen(2.5)
def s_ppv(rng):
    th = rng.choice([None, 10])
    d = rng.choice([None, "increase"])
    q = "Cảnh báo biến động giá mua" + (" tăng" if d else "") + (f" vượt {th}%" if th else "") + " 30 ngày qua"
    return q, [call("purchase_price_variance_alert", threshold_percent=th, direction=d, limit=10)]


@scen(2)
def s_matching(rng):
    return rng.choice(["Đối soát PO với phiếu nhập kho, có đơn nào nhận thiếu không?", "Sai lệch ba bên giữa đơn mua và nhập kho"]), \
        [call("resolve_matching_discrepancy", limit=10)]


@scen(2.5)
def s_fast_order(rng):
    p = rng.choice(PRODUCTS)
    qty = rng.choice([None, 20, 50, 100])
    q = f"Phân tích nhu cầu nhập và giá mua mã {p['sku']}" + (f", định đặt {qty} cái" if qty else "")
    return q, [call("procurement_fast_order", sku=p["sku"], quantity=qty)]


# --- bán kèm / báo giá / tạo đơn
@scen(3)
def s_quote(rng):
    p, c = rng.choice(PRODUCTS), rng.choice(CUSTOMERS)
    qty = rng.choice([1, 5, 10, 30])
    disc = rng.choice([None, None, 8, 12])
    q = f"Báo giá {qty} cái {p['sku']} cho khách {c['code']}" + (f" với chiết khấu {disc}%" if disc else "")
    return q, [call("instant_quote_check", sku=p["sku"], customer_code=c["code"], quantity=qty, custom_discount_percent=disc)]


@scen(3)
def s_create_order(rng):
    c = rng.choice(CUSTOMERS)
    ps = rng.sample(PRODUCTS, rng.choice([1, 1, 2, 3]))
    qty = [rng.choice([2, 5, 10, 20]) for _ in ps]
    lines = ", ".join(f"{n} {p['sku']}" for n, p in zip(qty, ps))
    q = rng.choice([f"Tạo đơn bán cho khách {c['code']}: {lines}", f"Lên đơn {lines} cho {c['code']}"])
    return q, [call("create_sales_order_nlp", customer_code=c["code"],
                    items=[{"sku": p["sku"], "quantity": n} for p, n in zip(ps, qty)])]


@scen(2)
def s_bundle(rng):
    p = rng.choice(PRODUCTS)
    return f"Bán {p['sku']} thì nên bán kèm phụ kiện gì?", [call("suggest_accessory_bundle", sku=p["sku"], limit=5)]


# --- tài liệu
POLICY_Q = [("Quy trình tạo đơn bán hàng như thế nào?", "business"), ("Hướng dẫn nhập kho khi nhận hàng từ nhà cung cấp", "business"),
            ("Lỗi 409 khi duyệt đơn là do đâu?", "faq"), ("Quy định về hạn mức công nợ của đại lý?", "policy"),
            ("Quy trình xử lý hàng trả lại?", "business"), ("Giữ hàng xảy ra ở bước nào?", "business"),
            ("Hệ thống ERP gồm những dịch vụ nào?", "technical"), ("Chính sách bảo hành đổi trả áp dụng thế nào?", "policy"),
            ("Quy định nghỉ phép năm của nhân viên?", None), ("Quy trình báo giá cho đại lý?", "business")]


@scen(5)
def s_policy(rng):
    q, cat = rng.choice(POLICY_Q)
    return q, [call("search_company_policy", query=q.rstrip("?"), category=cat if rng.random() < 0.5 else None, limit=4)]


@scen(1)
def s_eoffice(rng):
    txt = rng.choice(["Tờ trình xin mua bổ sung 20 máy lạnh Toshiba cho kho Hà Nội, tổng giá trị 400 triệu đồng.",
                      "Công văn đề nghị gia hạn thanh toán công nợ 30 ngày của đại lý Vạn Phúc."])
    return f"Tóm tắt giúp mình văn bản này và đề xuất tuyến duyệt: {txt}", [call("eoffice_doc_summarizer_dispatch", content=txt)]


# --- nhiều ý: hai tool song song
@scen(5)
def s_multi(rng):
    pt, s, e, om = pick_period(rng)
    k = rng.choice(["sales_ar", "sales_inv", "cmp_top", "ar_credit"])
    d = {} if default_30(s, e) else dates(s, e, om, rng)
    if k == "sales_ar":
        return f"Doanh thu {pt} là bao nhiêu và tổng công nợ quá hạn hiện tại?", [call("sales_report", **d), call("receivables_report")]
    if k == "sales_inv":
        return f"Doanh thu {pt} và hiện có bao nhiêu mã hết hàng?", [call("sales_report", **d), call("inventory_status", mode="out_of_stock", limit=5)]
    if k == "cmp_top":
        m1 = rng.randint(3, 10)
        (s1, e1), (s0, e0) = month_range(2026, m1), month_range(2026, m1 - 1)
        return (f"So sánh doanh thu tháng {m1} với tháng {m1 - 1}/2026 và cho biết top 3 sản phẩm bán chạy tháng {m1}",
                [call("compare_sales", period_a_start=s1.isoformat(), period_a_end=e1.isoformat(),
                      period_b_start=s0.isoformat(), period_b_end=e0.isoformat()),
                 call("sales_report", start_date=s1.isoformat(), end_date=e1.isoformat(), group_by="product", top_n=3)])
    return "Tổng công nợ quá hạn và khách nào rủi ro tín dụng cao nhất?", [call("receivables_report", mode="overdue", top_n=5),
                                                                          call("credit_risk_radar", risk_level="HIGH", limit=3)]


# --- không gọi tool
@scen(5)
def s_ask_back(rng):
    p, c = rng.choice(PRODUCTS), rng.choice(CUSTOMERS)
    sc = short_code(p["sku"], rng)
    kind = rng.choice(["card", "quote", "fast", "bundle", "order", "quote_nocust"])
    if kind == "card":
        q, need = f"Cho tôi thẻ kho của mã {sc} trong tháng 10/2026", "thẻ kho"
    elif kind == "quote":
        q, need = f"Báo giá 5 cái {sc} cho khách {c['name']}", "báo giá"
    elif kind == "fast":
        q, need = f"Đặt mua nhanh {sc}", "phân tích đặt mua"
    elif kind == "bundle":
        q, need = f"Bán {sc} nên kèm phụ kiện nào?", "gợi ý bán kèm"
    elif kind == "order":
        q, need = f"Tạo đơn bán 5 cái {sc} cho khách {c['name']}", "tạo đơn"
    else:
        q, need = f"Báo giá 10 cái {p['sku']} giúp mình", "báo giá"
    if kind == "quote_nocust":
        ans = (f"Để {need} mã {p['sku']} mình cần thêm **mã khách hàng đầy đủ** (ví dụ DI-14998, DE-00123) để áp chiết khấu theo phân hạng "
               "và kiểm tra công nợ. Bạn cho mình mã khách nhé.")
    else:
        ans = (f"Để {need} mình cần **Internal Code đầy đủ** của sản phẩm" + (" và **mã khách hàng đầy đủ** (ví dụ DI-14998)" if kind in ("quote", "order") else "")
               + f", không dùng được mã rút gọn \"{sc}\". Bạn cho mình mã đầy đủ (ví dụ CFS-13VDM-COM) nhé.")
    return q, ans


OFF = [("Hôm nay thời tiết Hà Nội thế nào?", "Mình là trợ lý nội bộ của Smart ERP nên không tra cứu được thời tiết. Mình có thể hỗ trợ doanh số, tồn kho, công nợ hay quy trình ERP."),
       ("Viết giúp mình bài thơ về mùa thu", "Mình chỉ hỗ trợ các việc liên quan đến công việc ERP như doanh số, tồn kho, công nợ, mua hàng nên không viết thơ được. Bạn cần tra số liệu gì không?"),
       ("Ai là tổng thống Mỹ hiện nay?", "Câu này ngoài phạm vi công việc ERP nên mình xin phép không trả lời. Bạn cần mình tra số liệu nào của công ty không?"),
       ("Viết giúp mình đoạn code Python sắp xếp danh sách", "Mình là trợ lý cho dữ liệu và quy trình của Smart ERP nên không hỗ trợ viết code chung. Bạn cần xem số liệu nào không?"),
       ("Gợi ý quán ăn trưa quanh văn phòng", "Mình chỉ hỗ trợ công việc liên quan đến ERP nên không gợi ý quán ăn được. Cần tra doanh số hay tồn kho thì cứ hỏi mình nhé.")]


@scen(2)
def s_offtopic(rng):
    q, a = rng.choice(OFF)
    return q, a


@scen(2)
def s_denied(rng):
    """Người hỏi thiếu quyền: tool không có trong danh sách → từ chối đúng, nêu phạm vi, không bịa số."""
    pool = [("Tổng công nợ phải thu hiện tại là bao nhiêu?", "receivables_report"), ("Top 3 khách còn nợ nhiều nhất?", "receivables_report"),
            ("Đánh giá rủi ro tín dụng các khách hàng", "credit_risk_radar"), ("Dự báo dòng tiền 30 ngày tới", "cash_flow_forecast_30d"),
            ("Có đơn mua nào đang giao trễ không?", "purchase_report"), ("Thông tin nhà cung cấp NCC-008", "supplier_info"),
            ("Hiện có bao nhiêu mã hàng đã hết hàng?", "inventory_status"), ("Doanh thu tháng 10/2026 là bao nhiêu?", "sales_report"),
            ("Thông tin khách hàng DE-07258", "customer_info"), ("Tồn kho tủ lạnh Hisense còn bao nhiêu?", "inventory_status")]
    q, tool = rng.choice(pool)
    return q, ("DENIED", tool)


# ================================================================== dựng mẫu
def tool_call_msg(calls, idx0):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"call_{idx0 + i}", "type": "function", "function": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]}


ONLY: set[str] = set()
ADMIN_ONLY = False


def make_sample(rng, bench_q):
    pool = [(w, f) for w, f in SCEN if not ONLY or f.__name__ in ONLY]
    weight, fn = rng.choices(pool, [w for w, _ in pool])[0]
    actor = ACTORS[0][1] if ADMIN_ONLY else pick_actor(rng)
    out = fn(rng)
    q, plan = out
    q = noisy(q, rng)
    if unaccent(q) in bench_q:
        raise Skip("trùng benchmark")
    decision = router.route(actor, q)
    tools = decision.tools
    schemas = [t.schema() for t in tools]
    prompt, _ = agent._system_prompt(actor)
    msgs = [{"role": "system", "content": prompt}, {"role": "user", "content": q}]
    kind = fn.__name__
    if isinstance(plan, str):                                       # trả lời thẳng (hỏi lại / ngoài phạm vi)
        msgs.append({"role": "assistant", "content": plan})
        return {"kind": kind, "messages": msgs, "tools": schemas}
    if isinstance(plan, tuple) and plan[0] == "DENIED":
        if actor.can(*next(t for t in TOOLS if t.name == plan[1]).permissions):
            raise Skip("có quyền")
        if any(t.name == plan[1] for t in tools):
            raise Skip("tool vẫn lộ")
        scope = TOOL_SCOPE.get(plan[1], "phần này")
        msgs.append({"role": "assistant", "content": rng.choice([
            f"Tài khoản của bạn chưa được cấp quyền xem {scope}, nên mình không tra cứu được. Bạn liên hệ quản trị viên để được cấp quyền nhé.",
            f"Xin lỗi, bạn chưa có quyền xem {scope}. Nếu cần số liệu này, hãy nhờ quản trị viên cấp quyền hoặc người có quyền tra giúp."])})
        return {"kind": kind, "messages": msgs, "tools": schemas}
    names = {t.name for t in tools}
    results = []
    lacking = [n for n, _ in plan if n not in names]
    if lacking:
        tool = next(t for t in TOOLS if t.name == lacking[0])
        if len(plan) == 1 and not actor.can(*tool.permissions):       # thiếu quyền thật → từ chối, không gọi tool
            scope = TOOL_SCOPE.get(tool.name, "phần này")
            msgs.append({"role": "assistant", "content": rng.choice([
                f"Tài khoản của bạn chưa được cấp quyền xem {scope}, nên mình không tra cứu được. Bạn liên hệ quản trị viên để được cấp quyền nhé.",
                f"Xin lỗi, bạn chưa có quyền xem {scope}. Nếu cần số liệu này, hãy nhờ quản trị viên cấp quyền hoặc người có quyền tra giúp."])})
            return {"kind": kind + ":denied", "messages": msgs, "tools": schemas}
        raise Skip("tool không có cho người này")
    for name, args in plan:
        res = run_tool(actor, name, args)
        if "loi" in res and name not in ("stock_card_trace",):
            raise Skip(f"lỗi {name}: {res['loi'][:60]}")
        content = json.dumps(res, ensure_ascii=False, default=str)
        if len(content) > MAX_RESULT_CHARS:
            raise Skip("kết quả quá dài")
        if name in ("sales_report",) and res.get("tong", {}).get("so_don", 1) == 0:
            raise Skip("rỗng")
        if name in ("inventory_status", "customer_info", "product_info", "order_list", "supplier_info") and \
                not (res.get("dong") or res.get("ket_qua")):
            raise Skip("không có dòng")
        results.append((name, args, res, content))
    msgs.append(tool_call_msg([(n, a) for n, a, _, _ in results], 1))
    for i, (_, _, _, content) in enumerate(results):
        msgs.append({"role": "tool", "tool_call_id": f"call_{1 + i}", "content": content})
    answers = [render(n, a, r, rng) for n, a, r, _ in results]
    msgs.append({"role": "assistant", "content": "\n\n".join(answers)})
    return {"kind": kind, "messages": msgs, "tools": schemas}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1800)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="/tmp/v3.jsonl")
    ap.add_argument("--only", default="", help="chỉ sinh các kịch bản này (tên hàm, cách nhau bằng dấu phẩy); dùng bổ sung tool hiếm")
    ap.add_argument("--admin", action="store_true", help="luôn dùng tài khoản quản trị")
    args = ap.parse_args()
    global ONLY, ADMIN_ONLY
    ONLY = {x for x in args.only.split(",") if x}
    ADMIN_ONLY = args.admin
    rng = random.Random(args.seed)
    from bench.questions import Q
    bench_q = {unaccent(x["q"]) for x in Q}
    out, seen, why, kinds = [], set(), Counter(), Counter()
    tries = 0
    while len(out) < args.n and tries < args.n * 12:
        tries += 1
        try:
            s = make_sample(rng, bench_q)
        except Skip as exc:
            why[str(exc).split(":")[0]] += 1
            continue
        key = (s["messages"][1]["content"], json.dumps(s["messages"][2], sort_keys=True, ensure_ascii=False)[:300])
        if key in seen:
            why["trùng"] += 1
            continue
        seen.add(key)
        kinds[s["kind"]] += 1
        out.append(s)
    with open(args.out, "w", encoding="utf-8") as f:
        for s in out:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"Đã sinh {len(out)} mẫu / {tries} lượt thử -> {args.out}")
    print("Lý do bỏ:", dict(why.most_common(8)))
    print("Theo kịch bản:", dict(kinds.most_common()))
    tl = Counter(c["function"]["name"] for s in out for m in s["messages"] for c in m.get("tool_calls", []))
    print(f"Số tool khác nhau được gọi: {len(tl)}/{len(TOOLS)};", dict(tl.most_common()))
    chars = sorted(sum(len(m.get("content") or "") for m in s["messages"]) + len(json.dumps(s["tools"], ensure_ascii=False)) for s in out)
    print("Ký tự/mẫu: trung vị", chars[len(chars) // 2], "p95", chars[int(len(chars) * .95)], "max", chars[-1])


if __name__ == "__main__":
    main()
