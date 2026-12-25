"""Dữ liệu fine-tune cho 15 tool tra cứu trực tiếp: kết quả thật từ API đang chạy, dùng lại máy sinh của gen_v3.

Chạy trong container ai-service (cần cả stack, đăng nhập bằng tài khoản mẫu dev):
  AI_PROMPT_STYLE=compact python -m bench.gen_live --n 900 --seed 61 --out /tmp/live_bosung.jsonl

Câu trùng bench.questions_live bị loại để bộ đó còn dùng được làm bài kiểm tra.
"""
from __future__ import annotations

import re
from dataclasses import replace

from bench import gen_v3 as g
from bench import questions_live
from app.infrastructure import live_client

# ------------------------------------------------------------------ đăng nhập, nhớ đệm
EMAILS = ["admin", "sale", "sale.manager", "purchase", "purchase.manager", "technical", "technical.manager",
          "finance", "finance.manager", "logistic", "logistic.manager"]
TOKENS = [questions_live.login(f"{e}@erp.local") for e in EMAILS]
ADMIN = TOKENS[0]
SELF_TOOLS = {"approvals_inbox", "leave_info", "attendance_info", "payslip_info", "my_notifications"}

_get, _cache = live_client.get, {}


def cached_get(actor, service, path, params=None):
    key = (actor.token, service, path, repr(sorted((params or {}).items())))
    if key not in _cache:
        _cache[key] = _get(actor, service, path, params)
    return _cache[key]


live_client.get = cached_get

# ------------------------------------------------------------------ người hỏi (quyền theo IdentitySeeder + ai.use)
_SALE = ["quotation.view", "order.view", "delivery.view", "sale_return.view", "catalog.view", "customer.view",
         "inventory.view"]
_PERSONAS = [
    (0.45, "Nguyễn Văn An", "SUPER_ADMIN", []),
    (0.10, "Trần Thị Bích", "SALE", _SALE),
    (0.07, "Lê Quang Huy", "SALE_MANAGER", _SALE + ["quotation.manage", "delivery.manage"]),
    (0.09, "Phạm Minh Đức", "PURCHASE", ["purchase.view", "catalog.view", "supplier.view", "inventory.view"]),
    (0.09, "Hoàng Thu Hà", "LOGISTIC", ["sale_return.view", "inventory.view", "invoice.view", "invoice.manage"]),
    (0.14, "Vũ Ngọc Lan", "FINANCE_ACCOUNTING", ["finance.view", "invoice.view", "sale_return.view", "delivery.view",
                                                  "catalog.view", "inventory.view"]),
    (0.06, "Đỗ Đức Long", "TECHNICAL", ["sale_return.view", "catalog.view", "inventory.view"]),
]
g.ACTORS = [(w, g.Actor(990100 + i, name, f"live{i}@erp.local", [role], {"ai.use", *perms} if perms else set(),
                        token=ADMIN))
            for i, (w, name, role, perms) in enumerate(_PERSONAS)]

_run_tool, _rng_token = g.run_tool, g.random.Random(7)


def run_tool(actor, name, args):
    if name in SELF_TOOLS:  # việc "của tôi": lấy dữ liệu của nhiều tài khoản cho đa dạng
        actor = replace(actor, token=_rng_token.choice(TOKENS))
    return _run_tool(actor, name, args)


g.run_tool = run_tool


# ------------------------------------------------------------------ thực thể thật
def _data(service, path, **params):
    return cached_get(g.ACTORS[0][1], service, path, params)["data"]


DELIVERIES = _data("sales", "/api/deliveries", per_page=200)
QUOTATIONS = _data("sales", "/api/quotations", per_page=200)
INVOICES = _data("sales", "/api/invoices", per_page=200)
VAT = _data("sales", "/api/vat-invoices", per_page=200)
VOUCHERS = _data("finance", "/api/vouchers")
REQUISITIONS = _data("purchase", "/api/v1/purchase/requisitions")[:300]
PINVOICES = _data("purchase", "/api/v1/purchase/invoices")[:300]
RECEIPTS = _data("purchase", "/api/v1/purchase/receipts")[:300]
RESERVED = _data("inventory", "/api/v1/inventory/reservations/transactions", pageSize=300)
USERS = _data("identity", "/api/users")
DEPARTMENTS = _data("identity", "/api/departments")

# ------------------------------------------------------------------ loại câu trùng bộ kiểm tra
def _norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", g.unaccent(s).lower()).split())


HELD_OUT = {_norm(x["q"]) for x in questions_live.Q}
_noisy = g.noisy


def noisy(q, rng):
    if _norm(q) in HELD_OUT:
        raise g.Skip("trùng bộ kiểm tra")
    return _noisy(q, rng)


g.noisy = noisy

# ------------------------------------------------------------------ dựng câu trả lời
VI = {"PENDING": "Chờ xử lý", "APPROVED": "Đã duyệt", "REJECTED": "Từ chối", "RETURNED": "Trả lại",
      "CANCELLED": "Đã hủy", "DRAFT": "Nháp", "CONVERTED": "Đã lên đơn", "SENT": "Đã gửi", "POSTED": "Đã ghi sổ",
      "Posted": "Đã ghi sổ", "Approved": "Đã duyệt", "Pending": "Chờ duyệt", "Rejected": "Từ chối",
      "Confirmed": "Đã xác nhận", "Matched": "Khớp", "Synced": "Đã đồng bộ", "FullyOrdered": "Đã đặt đủ",
      "PartiallyOrdered": "Đặt một phần", "NotOrdered": "Chưa đặt", "UNPOSTED": "Chưa ghi sổ",
      "SENT_TO_WAREHOUSE": "Đã gửi kho", "DELIVERED": "Đã giao", "SHIPPING": "Đang giao", "COMPLETED": "Hoàn tất",
      "CASH_RECEIPT": "Phiếu thu", "CASH_PAYMENT": "Phiếu chi", "BANK_RECEIPT": "Báo có", "BANK_PAYMENT": "Báo nợ",
      "PRESENT": "Đi làm", "ABSENT": "Vắng", "LEAVE": "Nghỉ phép", "WEEKEND": "Cuối tuần", "HOLIDAY": "Nghỉ lễ",
      "MISSING_PUNCH": "Thiếu chấm công", "LATE": "Đi muộn", "SALES_ORDER": "Đơn bán"}
g.LABEL.update({
    "code": "Mã", "type_label": "Loại hồ sơ", "requester_name": "Người gửi", "title": "Nội dung",
    "trang_thai_buoc_duyet": "Trạng thái", "ngay_gui": "Ngày gửi", "user_name": "Nhân viên", "total_days": "Số ngày",
    "status": "Trạng thái", "reason": "Lý do", "loai_phep": "Loại phép", "tu_ngay": "Từ ngày", "den_ngay": "Đến ngày",
    "first_in": "Giờ vào", "last_out": "Giờ ra", "late_minutes": "Phút muộn", "ot_minutes": "Phút tăng ca",
    "tieu_de": "Tiêu đề", "noi_dung": "Nội dung", "request_number": "Số phiếu", "order_number": "Số đơn",
    "customer_name": "Khách hàng", "warehouse_name": "Kho", "ngay_yeu_cau": "Ngày yêu cầu",
    "quotation_number": "Số báo giá", "customer_code": "Mã khách", "total_amount": "Tổng tiền",
    "invoice_number": "Số hóa đơn", "delivery_request_number": "Phiếu giao", "warehouse_status": "Kho",
    "accounting_status": "Kế toán", "invoice_series": "Ký hiệu", "sales_invoice_number": "Hóa đơn bán",
    "product_name": "Sản phẩm", "remaining_invoice_quantity": "SL chưa xuất HĐ", "voucher_number": "Số chứng từ",
    "voucher_type": "Loại", "party_name": "Đối tượng", "thu": "Thu", "chi": "Chi", "so_du": "Số dư",
    "approval_status": "Duyệt", "order_status": "Đặt hàng", "priority": "Ưu tiên", "po_code": "Số PO",
    "grand_total": "Tổng tiền", "matching_status": "Đối chiếu", "supplier_invoice_number": "Số HĐ NCC",
    "nha_cung_cap": "Nhà cung cấp", "name": "Tên", "location": "Vị trí", "total_on_hand": "Tồn thực tế",
    "total_available": "Khả dụng", "document_id": "Chứng từ", "quantity_delta": "Thay đổi", "so_luong": "Số lượng",
    "employee_code": "Mã NV", "email": "Email", "department_name": "Phòng ban", "truong_phong": "Trưởng phòng",
    "email_truong_phong": "Email trưởng phòng", "so_nhan_vien": "Số người", "ngay": "Ngày", "ten": "Tên",
    "ky_luong": "Kỳ lương", "thuc_linh": "Thực lĩnh", "tong_thu_nhap": "Tổng thu nhập", "description": "Diễn giải",
    "document_type": "Loại chứng từ", "balance_after": "Còn lại", "notes": "Ghi chú", "line_manager_name": "Quản lý trực tiếp",
    "early_minutes": "Phút về sớm", "manager_name": "Trưởng phòng", "manager_email": "Email trưởng phòng",
    "ngay_bao_gia": "Ngày báo giá", "ngay_giao_du_kien": "Giao dự kiến", "ngay_hoa_don": "Ngày hóa đơn",
    "ngay_xuat_kho": "Ngày xuất kho", "ngay_tao": "Ngày tạo", "return_number": "Số phiếu trả",
})

# cột đáng xem của từng loại danh sách (mặc định là 5 khóa đầu, dễ mất cột trạng thái)
COLUMNS = {
    "delivery_list": ("request_number", "customer_name", "status", "ngay_yeu_cau", "ngay_giao_du_kien"),
    "quotation_list": ("quotation_number", "customer_name", "ngay_bao_gia", "total_amount", "status"),
    "sales": ("invoice_number", "ngay_hoa_don", "total_amount", "warehouse_status", "accounting_status"),
    "vat": ("invoice_number", "ngay_hoa_don", "customer_name", "total_amount", "sales_invoice_number"),
    "unbilled": ("invoice_number", "customer_name", "sku", "remaining_invoice_quantity", "total_amount"),
    "requisition": ("code", "ngay", "approval_status", "order_status", "priority"),
    "invoice": ("code", "nha_cung_cap", "ngay", "grand_total", "status"),
    "receipt": ("code", "po_code", "nha_cung_cap", "ngay", "status"),
    "voucher": ("voucher_number", "ngay", "voucher_type", "party_name", "total_amount"),
}


def vi(rows):
    return [{k: VI.get(v, v) if isinstance(v, str) else v for k, v in r.items()} for r in rows]


def listing(intro, res, view=None, empty="Mình không tìm thấy bản ghi nào phù hợp."):
    rows = res.get("danh_sach") or []
    if view in COLUMNS:
        rows = [{c: r.get(c, "—") for c in COLUMNS[view]} for r in rows]
    note = "".join(f"\n\n_{res[k]}_" for k in ("ghi_chu", "pham_vi") if res.get(k))
    if not rows:
        return empty + note
    total = res.get("tong") or res.get("so_ket_qua")
    head = f"{intro}" + (f" (tổng {total})" if total else "") + ":"
    return head + "\n\n" + g.table(vi(rows), 7, 5) + note


def render_live(name, args, res, rng):
    if "loi" in res:
        return f"Mình chưa lấy được dữ liệu: {res['loi']}."
    if name == "approvals_inbox":
        n = res.get("so_viec_dang_cho_toi_duyet")
        head = f"Bạn đang có **{n}** hồ sơ chờ duyệt." if n else "Hiện không có hồ sơ nào đang chờ bạn duyệt."
        if not res.get("danh_sach"):
            return head
        rows = vi(res["danh_sach"])
        return head + "\n\n" + g.table(rows, 7, 5)
    if name == "leave_info":
        what = args.get("what")
        if what == "balance":
            if "con_lai" not in res:
                return res.get("thong_bao", "Chưa có quỹ phép cho năm này.")
            return (f"Phép năm {res['nam']}: bạn còn **{res['con_lai']} ngày** (được cấp {res['phep_duoc_cap']}, "
                    f"đã dùng {res['da_dung']}, đang chờ duyệt {res['dang_cho_duyet']}).")
        if what == "holidays":
            days = res.get("ngay_nghi_le") or []
            if not days:
                return "Chưa có lịch nghỉ lễ cho năm này."
            return "Lịch nghỉ lễ:\n\n" + g.table(days, 12, 2)
        if what == "calendar":
            return listing("Lịch nghỉ của mọi người", res, empty="Không có ai đăng ký nghỉ trong kỳ này.")
        return listing("Các đơn nghỉ phép", res, empty="Không có đơn nghỉ phép nào phù hợp.")
    if name == "attendance_info":
        t = res["tong_hop"]
        head = (f"Chấm công tháng {res['thang']}: {t['cong_thuc_te']} công, đi muộn {t['so_lan_di_muon']} lần "
                f"({t['phut_di_muon']} phút), vắng {t['ngay_vang']} ngày, thiếu chấm công {t['ngay_thieu_cham_cong']} ngày, "
                f"nghỉ phép có lương {t['nghi_phep_co_luong']}, không lương {t['nghi_khong_luong']}.")
        rows = res.get("ngay_can_chu_y") or []
        return head + ("\n\nCác ngày cần chú ý:\n\n" + g.table(vi(rows[-7:]), 7, 4) if rows else "")
    if name == "payslip_info":
        if "phieu_luong_cua_toi" not in res:
            return res.get("thong_bao", "Chưa có phiếu lương.")
        p = res["phieu_luong_cua_toi"][0]
        return (f"Phiếu lương kỳ {p['ky_luong']}: thực lĩnh **{p['thuc_linh']}**.\n\n"
                f"- Lương cơ bản: {p['luong_co_ban']}\n- Phụ cấp: {p['phu_cap']}\n- Tăng ca: {p['tien_tang_ca']}\n"
                f"- Thưởng: {p['thuong']}\n- Tổng thu nhập: {p['tong_thu_nhap']}\n- Bảo hiểm: {p['bao_hiem']}\n"
                f"- Thuế TNCN: {p['thue_tncn']}\n- Ngày công: {p['ngay_cong_tinh_luong']}/{p['ngay_cong_chuan']}")
    if name == "my_notifications":
        head = f"Bạn có **{res.get('so_chua_doc') or 0}** thông báo chưa đọc."
        rows = res.get("danh_sach") or []
        return head + ("\n\n" + "\n".join(f"- {r['ngay']}: {r['tieu_de']}" for r in rows[:7]) if rows else "")
    if name == "delivery_list":
        return listing("Yêu cầu giao hàng", res, name)
    if name == "quotation_list":
        return listing("Báo giá", res, name)
    if name == "sales_invoice_list":
        title = {"vat": "Hóa đơn VAT", "unbilled": "Hàng đã xuất kho chưa xuất hóa đơn VAT"}.get(args.get("kind"),
                                                                                                "Hóa đơn bán")
        return listing(title, res, args.get("kind") or "sales")
    if name == "sales_return_list":
        return listing("Hàng bán trả lại", res, empty="Hiện không có hồ sơ trả hàng nào phù hợp.")
    if name == "cash_bank_book":
        if args.get("book") == "voucher":
            return listing("Chứng từ thu chi", res, "voucher")
        head = f"{res['so'].capitalize()}: thu **{res['tong_thu']}**, chi **{res['tong_chi']}**"
        if "so_du_cuoi_ky" in res:
            head += f", số dư cuối kỳ **{res['so_du_cuoi_ky']}**"
        rows = res.get("giao_dich_moi_nhat") or []
        body = "\n\n" + g.table(rows, 7, 5) if rows else "\n\nKhông có giao dịch trong kỳ."
        return head + f" ({res['so_chung_tu']} chứng từ)." + body + f"\n\n_{res['ghi_chu_pham_vi']}_"
    if name == "purchase_document_list":
        title = {"requisition": "Đề nghị mua hàng", "return": "Phiếu trả nhà cung cấp", "invoice": "Hóa đơn nhà cung cấp",
                 "receipt": "Phiếu nhập hàng", "inquiry": "Yêu cầu hỏi hàng"}[args["kind"]]
        rows = [{k: v for k, v in r.items() if k != "hang"} for r in res.get("danh_sach") or []]
        return listing(title, {**res, "danh_sach": rows}, args["kind"],
                       empty=f"Hiện không có {title.lower()} nào phù hợp.")
    if name == "warehouse_list":
        return "Các kho hiện có:\n\n" + g.table(res["danh_sach_kho"], 7, 5)
    if name == "stock_reservations":
        parts = []
        if res.get("san_pham"):
            held = res.get("dang_giu_cho") or []
            parts.append(f"**{res['san_pham']['sku']}** đang giữ chỗ: "
                         + (", ".join(f"{h['so_luong']} tại {h['kho']}" for h in held) if held else "không có") + ".")
        rows = res.get("lich_su_giu_cho") or []
        parts.append("Lịch sử giữ chỗ:\n\n" + g.table(vi(rows), 7, 5) if rows else "Không có phát sinh giữ chỗ nào.")
        return "\n\n".join(parts)
    if name == "staff_directory":
        if "phong_ban" in res:
            rows = [{c: r.get(c, "—") for c in ("name", "manager_name", "manager_email", "so_nhan_vien")}
                    for r in res["phong_ban"]]
            return "Các phòng ban:\n\n" + g.table(rows, 8, 4)
        return listing("Nhân viên", res, empty="Mình không tìm thấy nhân viên nào khớp.")
    if name == "product_price_history":
        p = res["san_pham"]
        head = f"**{p['sku']}** ({p['ten']}): giá niêm yết hiện tại {p['gia_niem_yet_hien_tai']}."
        if not res.get("lich_su"):
            return head + " Chưa ghi nhận lần đổi giá nào."
        return head + f" Đã đổi giá {res['so_lan_doi_gia']} lần:\n\n" + g.table(res["lich_su"], 7, 5)
    return g.generic(name, res)


g.render = render_live

# ------------------------------------------------------------------ kịch bản
g.SCEN.clear()
scen, call = g.scen, g.call


def month(rng):
    """(cách nói, tham số month, ngày đầu, ngày cuối) cho các tháng có dữ liệu."""
    m = rng.randint(7, 11)
    s, e = g.month_range(2026, m)
    return rng.choice([f"tháng {m}/2026", f"tháng {m}", f"tháng {m} năm 2026"]), f"2026-{m:02d}", s.isoformat(), e.isoformat()


def maybe_period(rng, share=0.5):
    """(đuôi câu, tham số ngày): một nửa số câu không nêu kỳ thì không truyền ngày."""
    if rng.random() > share:
        return "", {}
    say, _, s, e = month(rng)
    return " " + say, {"start_date": s, "end_date": e}


def one(rng, questions):
    return rng.choice(questions)


@scen(5)
def s_leave_balance(rng):
    q = one(rng, ["Tôi còn bao nhiêu ngày phép?", "Phép năm của tôi còn lại mấy ngày", "Mình đã dùng bao nhiêu ngày phép rồi?",
                  "Số dư nghỉ phép của tôi", "Năm nay tôi còn được nghỉ phép mấy hôm?", "Kiểm tra quỹ phép giúp mình",
                  "Tôi còn mấy ngày nghỉ phép?", "Ngày phép còn lại của mình"])
    return q, [call("leave_info", what="balance")]


@scen(4)
def s_leave_requests(rng):
    st, say = rng.choice([(None, ""), (None, ""), ("PENDING", " đang chờ duyệt"), ("APPROVED", " đã được duyệt"),
                          ("REJECTED", " bị từ chối")])
    if rng.random() < 0.3:
        q = one(rng, [f"Đơn nghỉ phép{say} của nhân viên trong nhóm tôi", f"Nhân viên tôi quản lý có đơn phép{say} nào?"])
        return q, [call("leave_info", what="requests", scope="team", status=st)]
    q = one(rng, [f"Các đơn nghỉ phép{say} của tôi", f"Cho xem đơn phép{say} mình đã gửi", f"Tôi có đơn nghỉ phép nào{say}?",
                  f"Lịch sử đơn phép{say} của mình"])
    return q, [call("leave_info", what="requests", status=st)]


@scen(2)
def s_holidays(rng):
    q = one(rng, ["Năm nay được nghỉ lễ những ngày nào?", "Lịch nghỉ lễ 2026", "Công ty nghỉ lễ hôm nào?",
                  "Cho mình danh sách ngày nghỉ lễ", "Lễ Quốc khánh nghỉ mấy ngày?", "Sắp tới có ngày nghỉ lễ nào không?"])
    return q, [call("leave_info", what="holidays")]


@scen(2)
def s_calendar(rng):
    say, m, _, _ = month(rng)
    if rng.random() < 0.4:
        return one(rng, ["Tháng này trong phòng ai nghỉ phép?", "Lịch nghỉ của cả phòng tháng này"]), \
            [call("leave_info", what="calendar")]
    return one(rng, [f"Lịch nghỉ phép của phòng {say}", f"{say.capitalize()} những ai nghỉ phép?",
                     f"Ai đăng ký nghỉ trong {say}?"]), [call("leave_info", what="calendar", month=m)]


@scen(5)
def s_approvals(rng):
    if rng.random() < 0.25:
        q = one(rng, ["Toàn bộ hồ sơ tôi đã và đang duyệt", "Lịch sử phê duyệt của mình", "Xem cả những đơn tôi đã duyệt",
                      "Các đơn từng chờ tôi duyệt, kể cả đã xử lý"])
        return q, [call("approvals_inbox", status="ALL")]
    q = one(rng, ["Có gì đang chờ tôi duyệt không?", "Việc cần duyệt của tôi", "Đơn nào đang đợi mình phê duyệt?",
                  "Tôi cần duyệt những gì hôm nay?", "Danh sách hồ sơ chờ duyệt", "Còn đơn nào chưa duyệt cần tôi xử lý?",
                  "Có đơn xin nghỉ nào chờ tôi duyệt không?", "Đề nghị thanh toán nào đang cần tôi duyệt?"])
    return q, [call("approvals_inbox")]


@scen(5)
def s_attendance(rng):
    if rng.random() < 0.3:
        q = one(rng, ["Chấm công tháng này của tôi", "Tháng này mình đi muộn mấy lần?", "Công tháng này của tôi được bao nhiêu?",
                      "Tôi tăng ca thế nào tháng này?", "Tháng này tôi có quên chấm công hôm nào không?"])
        return q, [call("attendance_info")]
    say, m, _, _ = month(rng)
    q = one(rng, [f"Bảng công {say} của tôi", f"{say.capitalize()} mình đi trễ mấy lần?", f"Xem chấm công {say}",
                  f"{say.capitalize()} tôi vắng bao nhiêu ngày?", f"Tôi được bao nhiêu công trong {say}?",
                  f"Giờ tăng ca {say} của mình"])
    return q, [call("attendance_info", month=m)]


@scen(5)
def s_payslip(rng):
    if rng.random() < 0.3:
        q = one(rng, ["Phiếu lương gần nhất của tôi", "Lương của tôi bao nhiêu?", "Cho mình xem phiếu lương",
                      "Kỳ lương mới nhất mình thực lĩnh bao nhiêu?", "Lương thực nhận của tôi"])
        return q, [call("payslip_info")]
    say, m, _, _ = month(rng)
    q = one(rng, [f"Phiếu lương {say} của tôi", f"Lương {say} mình thực lĩnh bao nhiêu?", f"{say.capitalize()} tôi nhận bao nhiêu lương?",
                  f"Bảo hiểm và thuế {say} của mình bị trừ bao nhiêu?", f"Xem lương tháng {int(m[-2:])} của tôi"])
    return q, [call("payslip_info", month=m)]


@scen(3)
def s_notifications(rng):
    if rng.random() < 0.5:
        q = one(rng, ["Có thông báo mới nào không?", "Thông báo chưa đọc của tôi", "Mình có thông báo gì chưa xem?"])
        return q, [call("my_notifications", unread_only=True)]
    q = one(rng, ["Xem thông báo gần đây", "Các thông báo mới nhất của tôi", "Hệ thống vừa thông báo gì cho mình?"])
    return q, [call("my_notifications")]


@scen(6)
def s_delivery_one(rng):
    d = rng.choice(DELIVERIES)
    key = rng.choice([d["request_number"], d.get("order_number") or d["request_number"]])
    q = one(rng, [f"Phiếu giao hàng {key} đến đâu rồi?", f"Trạng thái giao hàng của {key}", f"Đơn {key} đã giao hàng chưa?",
                  f"Kiểm tra giao hàng {key}", f"Tình hình giao hàng {key}"])
    return q, [call("delivery_list", search=key)]


@scen(4)
def s_delivery_list(rng):
    if rng.random() < 0.4:
        q = one(rng, ["Phiếu giao hàng nào đang chờ xử lý?", "Danh sách giao hàng chưa thực hiện",
                      "Còn yêu cầu giao hàng nào đang treo?"])
        return q, [call("delivery_list", status="PENDING")]
    if rng.random() < 0.5:
        name = rng.choice(DELIVERIES).get("customer_name")
        return f"Giao hàng cho khách {name} thế nào rồi?", [call("delivery_list", search=name)]
    say, dates = maybe_period(rng)
    return one(rng, [f"Các yêu cầu giao hàng{say}", f"Liệt kê phiếu giao hàng{say}"]), [call("delivery_list", **dates)]


@scen(6)
def s_quotation(rng):
    r = rng.random()
    x = rng.choice(QUOTATIONS)
    if r < 0.4:
        key = x["quotation_number"]
        return one(rng, [f"Báo giá {key} đang ở trạng thái nào?", f"Tra cứu báo giá {key}", f"Báo giá {key} đã duyệt chưa?",
                         f"Xem lại báo giá số {key}"]), [call("quotation_list", search=key)]
    if r < 0.65:
        name = x.get("customer_name")
        return one(rng, [f"Khách {name} đã được báo giá những gì?", f"Các báo giá đã lập cho {name}"]), \
            [call("quotation_list", search=name)]
    if r < 0.8:
        st, say = rng.choice([("CONVERTED", "đã lên đơn"), ("APPROVED", "đã duyệt"), ("DRAFT", "còn nháp")])
        return one(rng, [f"Những báo giá {say}", f"Danh sách báo giá {say}"]), [call("quotation_list", status=st)]
    say, dates = maybe_period(rng)
    return one(rng, [f"Danh sách báo giá{say}", f"Các báo giá đã lập{say}"]), [call("quotation_list", **dates)]


@scen(4)
def s_invoice_sales(rng):
    if rng.random() < 0.6:
        key = rng.choice(INVOICES)["invoice_number"]
        return one(rng, [f"Hóa đơn bán {key} trạng thái thế nào?", f"Tra cứu hóa đơn {key}", f"Hóa đơn {key} đã ghi sổ chưa?",
                         f"Kiểm tra hóa đơn bán hàng {key}"]), [call("sales_invoice_list", kind="sales", search=key)]
    return one(rng, ["Các hóa đơn bán mới nhất", "Liệt kê hóa đơn bán gần đây", "Hóa đơn bán hàng vừa lập"]), \
        [call("sales_invoice_list", kind="sales")]


@scen(4)
def s_invoice_vat(rng):
    r = rng.random()
    x = rng.choice(VAT)
    if r < 0.4:
        key = rng.choice([x["invoice_number"], x.get("order_number") or x["invoice_number"]])
        return one(rng, [f"Hóa đơn VAT {key}", f"Tra hóa đơn GTGT {key}", f"Hóa đơn đỏ số {key} xuất cho ai?"]), \
            [call("sales_invoice_list", kind="vat", search=key)]
    if r < 0.6:
        name = x.get("customer_name")
        return f"Hóa đơn VAT đã xuất cho {name}", [call("sales_invoice_list", kind="vat", search=name)]
    say, dates = maybe_period(rng)
    return one(rng, [f"Danh sách hóa đơn VAT{say}", f"Các hóa đơn GTGT đã xuất{say}", f"Liệt kê hóa đơn đỏ{say}"]), \
        [call("sales_invoice_list", kind="vat", **dates)]


@scen(3)
def s_invoice_unbilled(rng):
    q = one(rng, ["Những gì đã xuất kho nhưng chưa xuất hóa đơn VAT?", "Hàng đã giao mà chưa xuất hóa đơn",
                  "Danh sách chờ xuất hóa đơn GTGT", "Còn khoản nào chưa xuất hóa đơn đỏ?",
                  "Kiểm tra hàng chưa lập hóa đơn VAT", "Có gì đang chờ kế toán xuất hóa đơn không?"])
    return q, [call("sales_invoice_list", kind="unbilled")]


@scen(3)
def s_returns(rng):
    if rng.random() < 0.6:
        q = one(rng, ["Có yêu cầu trả hàng nào không?", "Danh sách khách xin trả lại hàng", "Hồ sơ đề nghị hàng bán trả lại",
                      "Yêu cầu trả hàng đang xử lý"])
        return q, [call("sales_return_list", kind="request")]
    q = one(rng, ["Phiếu hàng bán trả lại đã ghi sổ", "Hàng khách trả đã nhập lại những phiếu nào?",
                  "Liệt kê phiếu trả hàng bán đã hạch toán"])
    return q, [call("sales_return_list", kind="return")]


@scen(6)
def s_book(rng):
    book, name = rng.choice([("cash", "quỹ tiền mặt"), ("bank", "tiền gửi ngân hàng")])
    say, _, s, e = month(rng)
    if rng.random() < 0.2:
        return one(rng, [f"Số dư {name} hiện tại", f"Xem sổ {name}"]), [call("cash_bank_book", book=book)]
    q = one(rng, [f"Sổ {name} {say}", f"{say.capitalize()} {name} thu chi bao nhiêu?", f"Thu chi {name} {say}",
                  f"Số dư {name} cuối {say}", f"Cho xem sổ {name} trong {say}"])
    return q, [call("cash_bank_book", book=book, start_date=s, end_date=e)]


@scen(4)
def s_voucher(rng):
    r = rng.random()
    x = rng.choice(VOUCHERS)
    if r < 0.35:
        key = x["voucher_number"]
        return one(rng, [f"Chứng từ {key} nội dung gì?", f"Tra cứu chứng từ {key}", f"Phiếu {key} bao nhiêu tiền?"]), \
            [call("cash_bank_book", book="voucher", search=key)]
    if r < 0.6:
        name = x.get("party_name")
        return one(rng, [f"Phiếu thu chi của {name}", f"Các chứng từ liên quan đến {name}"]), \
            [call("cash_bank_book", book="voucher", search=name)]
    say, dates = maybe_period(rng)
    return one(rng, [f"Các phiếu thu chi{say}", f"Danh sách chứng từ thu chi{say}"]), \
        [call("cash_bank_book", book="voucher", **dates)]


PURCHASE_SAY = {
    "requisition": (["đề nghị mua hàng", "đề nghị mua", "phiếu đề nghị mua"], REQUISITIONS),
    "invoice": (["hóa đơn nhà cung cấp", "hóa đơn mua vào", "hóa đơn của bên cung cấp"], PINVOICES),
    "receipt": (["phiếu nhập hàng", "phiếu nhập kho từ nhà cung cấp", "phiếu nhận hàng"], RECEIPTS),
    "return": (["phiếu trả hàng nhà cung cấp", "lần trả hàng cho nhà cung cấp"], []),
    "inquiry": (["yêu cầu hỏi hàng", "phiếu hỏi hàng nhà cung cấp"], []),
}


@scen(10)
def s_purchase_docs(rng):
    kind = rng.choices(list(PURCHASE_SAY), [30, 25, 25, 10, 10])[0]
    words, rows = PURCHASE_SAY[kind]
    word = rng.choice(words)
    if rows and rng.random() < 0.4:
        key = rng.choice(rows)["code"]
        return one(rng, [f"Tra cứu {word} {key}", f"{word.capitalize()} {key} trạng thái gì?", f"Xem {word} số {key}"]), \
            [call("purchase_document_list", kind=kind, search=key)]
    say, dates = maybe_period(rng, 0.35 if rows else 0)
    q = one(rng, [f"Danh sách {word}{say}", f"Các {word} gần đây{say}", f"Liệt kê {word} mới nhất{say}",
                  f"Cho mình xem {word}{say}", f"Có {word} nào{say} không?"])
    return q, [call("purchase_document_list", kind=kind, **dates)]


@scen(2)
def s_warehouses(rng):
    q = one(rng, ["Danh sách kho", "Công ty có mấy kho?", "Các kho hiện tại nằm ở đâu?", "Cho mình biết những kho đang hoạt động",
                  "Kho nào được phép bán hàng?", "Thông tin các kho"])
    return q, [call("warehouse_list")]


@scen(4)
def s_reservations(rng):
    if rng.random() < 0.6:
        sku = rng.choice(g.PRODUCTS)["sku"]
        return one(rng, [f"Vì sao mã {sku} bị giữ chỗ?", f"{sku} đang giữ chỗ bao nhiêu?", f"Lịch sử giữ chỗ của {sku}",
                         f"Ai đang giữ hàng mã {sku}?"]), [call("stock_reservations", sku=sku)]
    doc = rng.choice(RESERVED)["document_id"]
    return one(rng, [f"Chứng từ {doc} giữ chỗ hàng nào?", f"Giữ chỗ tồn kho của {doc}", f"{doc} đã giữ hàng chưa?"]), \
        [call("stock_reservations", document_number=doc)]


@scen(6)
def s_staff(rng):
    r = rng.random()
    if r < 0.3:
        return one(rng, ["Công ty có những phòng ban nào?", "Danh sách phòng ban", "Ai là trưởng phòng các bộ phận?",
                         "Mỗi phòng có bao nhiêu nhân viên?"]), [call("staff_directory", what="departments")]
    if r < 0.5:
        d = rng.choice(DEPARTMENTS)["name"]
        short = d.replace("Phòng ", "").split(" &")[0]
        if rng.random() < 0.5:
            return one(rng, [f"Trưởng phòng {short.lower()} là ai?", f"Email của trưởng phòng {short.lower()}"]), \
                [call("staff_directory", what="departments")]
        return one(rng, [f"Phòng {short.lower()} gồm những ai?", f"Danh sách nhân viên phòng {short.lower()}"]), \
            [call("staff_directory", department=short)]
    u = rng.choice([x for x in USERS if "(" not in x["name"]])  # bỏ tài khoản mẫu đặt tên theo chức danh
    name = rng.choice([v for v in (u["name"], u.get("employee_code")) if v])
    return one(rng, [f"Email của {name} là gì?", f"Tìm nhân viên {name}", f"{name} thuộc phòng nào?",
                     f"Thông tin liên hệ của {name}"]), [call("staff_directory", search=name)]


@scen(3)
def s_price_history(rng):
    sku = rng.choice(g.PRODUCTS)["sku"]
    q = one(rng, [f"Lịch sử giá của {sku}", f"Mã {sku} đã đổi giá những lần nào?", f"Giá {sku} thay đổi ra sao theo thời gian?",
                  f"{sku} có tăng giá gần đây không?"])
    return q, [call("product_price_history", sku=sku)]


# thiếu quyền: tool không có trong danh sách → từ chối đúng
@scen(3)
def s_live_denied(rng):
    q, tool = rng.choice([("Sổ quỹ tiền mặt tháng này thế nào?", "cash_bank_book"), ("Xem phiếu thu chi gần đây", "cash_bank_book"),
                          ("Hóa đơn nhà cung cấp mới nhất", "purchase_document_list"), ("Danh sách đề nghị mua hàng", "purchase_document_list"),
                          ("Liệt kê hóa đơn VAT", "sales_invoice_list"), ("Phiếu giao hàng đang chờ", "delivery_list"),
                          ("Danh sách báo giá đã lập", "quotation_list")])
    return q, ("DENIED", tool)


if __name__ == "__main__":
    g.main()
