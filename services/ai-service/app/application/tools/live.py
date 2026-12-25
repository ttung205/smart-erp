"""Tool tra cứu trực tiếp từ API của các service (dữ liệu hiện thời, theo đúng người hỏi). Chỉ đọc.

Nhiều API không có đủ bộ lọc, nên tool lọc trên phần đã lấy về và ghi rõ trong `pham_vi` khi chưa lọc hết."""
from __future__ import annotations

from datetime import datetime, timezone

from ...domain.models import Actor
from ...infrastructure import live_client
from .common import unaccent

_PAGE = 200  # số bản ghi mới nhất lấy về ở các API có phân trang


# ---------- tiện ích ----------

def _limit(args: dict, default: int = 10, maximum: int = 30) -> int:
    return max(1, min(int(args.get("limit") or default), maximum))


def _day(value) -> str | None:
    """Chuẩn hóa ngày về YYYY-MM-DD (nhận ISO hoặc dd/mm/yyyy)."""
    text = str(value or "")[:10]
    if len(text) == 10 and text[2] == "/" and text[5] == "/":
        return f"{text[6:]}-{text[3:5]}-{text[:2]}"
    return text or None


_MONEY_FIELDS = frozenset({"total_amount", "grand_total", "subtotal", "vat_total"})


def _vnd(value) -> str | None:
    """Số tiền đúng đến đồng ("48.369.410 đ"): chứng từ và phiếu lương không được làm tròn như báo cáo."""
    if value in (None, ""):
        return None
    return f"{float(value):,.0f} đ".replace(",", ".")


def _pick(row: dict, *fields: str) -> dict:
    return {f: _vnd(row[f]) if f in _MONEY_FIELDS else row[f] for f in fields if row.get(f) not in (None, "")}


def _matches(row: dict, search: str | None, fields: tuple[str, ...]) -> bool:
    if not search:
        return True
    needle = unaccent(search)
    return any(needle in unaccent(str(row.get(f) or "")) for f in fields)


def _in_range(value, start: str | None, end: str | None) -> bool:
    day = _day(value)
    if not (start or end):
        return True
    return bool(day) and (not start or day >= start) and (not end or day <= end)


def _listing(rows: list, total: int, limit: int, shape, *, filtered_locally: bool = False) -> dict:
    """Gói kết quả dạng danh sách. `rows` là phần đã lọc, `total` là tổng số ở nguồn."""
    out = {"so_ket_qua": len(rows), "danh_sach": [shape(r) for r in rows[:limit]]}
    if len(rows) > limit:
        out["ghi_chu"] = f"Chỉ liệt kê {limit} dòng đầu"
    if filtered_locally and total > _PAGE:
        out["pham_vi"] = f"Chỉ lọc trong {_PAGE} bản ghi mới nhất trên tổng {total}"
    elif not filtered_locally:
        out["tong"] = total
    return out


def _total(body: dict) -> int:
    meta = body.get("meta") or {}
    return int(body.get("total") or meta.get("total") or len(body.get("data") or []))


def _supplier_names(actor: Actor) -> dict:
    """id -> tên nhà cung cấp; không có quyền thì bỏ qua, chứng từ vẫn hiện."""
    try:
        return {s["id"]: s["name"] for s in live_client.get(actor, "catalog", "/api/suppliers")["data"]}
    except live_client.LiveError:
        return {}


# ---------- việc của tôi: phê duyệt, phép, công, lương, thông báo ----------

def approvals_inbox(actor: Actor, args: dict) -> dict:
    status = args.get("status") or "PENDING"
    limit = _limit(args)
    body = live_client.get(actor, "eoffice", "/api/approvals/inbox", {"status": status, "per_page": limit})

    def shape(step: dict) -> dict:
        doc = step.get("document") or {}
        return {**_pick(doc, "type_label", "code", "requester_name", "title"),
                "trang_thai_buoc_duyet": step.get("status"), "ngay_gui": _day(doc.get("submitted_at"))}

    return {"so_viec_dang_cho_toi_duyet": body.get("pending_count"),
            **_listing(body["data"], _total(body), limit, shape)}


def leave_info(actor: Actor, args: dict) -> dict:
    what = args.get("what") or "balance"
    year = args.get("year")
    if what == "balance":
        data = live_client.get(actor, "eoffice", "/api/leave-balances/me", {"year": year}).get("data")
        if not data:
            return {"thong_bao": "Chưa có quỹ phép cho năm này"}
        return {"nam": data.get("year"), "phep_duoc_cap": data.get("opening_days"), "da_dung": data.get("used_days"),
                "dang_cho_duyet": data.get("pending_days"), "con_lai": data.get("remaining_days")}
    if what == "holidays":
        data = live_client.get(actor, "eoffice", "/api/holidays", {"year": year})["data"]
        return {"ngay_nghi_le": [{"ngay": _day(h.get("date")), "ten": h.get("name")} for h in data]}

    limit = _limit(args)
    if what == "calendar":
        data = live_client.get(actor, "eoffice", "/api/leave-calendar", {"month": args.get("month")})["data"]
        return _listing(data, len(data), limit, lambda r: {
            **_pick(r, "code", "user_name", "total_days", "status"),
            "tu_ngay": _day(r.get("start_date")), "den_ngay": _day(r.get("end_date"))})

    body = live_client.get(actor, "eoffice", "/api/leave-requests", {
        "scope": args.get("scope") or "mine", "status": args.get("status"), "year": year, "per_page": limit})

    def shape(r: dict) -> dict:
        return {**_pick(r, "code", "user_name", "total_days", "status", "reason"),
                "loai_phep": (r.get("leave_type") or {}).get("name"),
                "tu_ngay": _day(r.get("start_date")), "den_ngay": _day(r.get("end_date"))}

    return _listing(body["data"], _total(body), limit, shape)


def attendance_info(actor: Actor, args: dict) -> dict:
    data = live_client.get(actor, "eoffice", "/api/attendance/me", {"month": args.get("month")})["data"]
    summary = data.get("summary") or {}
    today = datetime.now(timezone.utc).date().isoformat()
    notable = []
    for d in data.get("days") or []:
        day = _day(d.get("work_date"))
        abnormal = d.get("late_minutes") or d.get("early_minutes") or d.get("ot_minutes") \
            or d.get("status") not in ("PRESENT", "WEEKEND")
        if abnormal and day and day <= today:
            notable.append({"ngay": day, "trang_thai": d.get("status"),
                            **_pick(d, "first_in", "last_out", "late_minutes", "early_minutes", "ot_minutes")})
    return {"thang": data.get("month"),
            "tong_hop": {"cong_thuc_te": summary.get("work_days"), "so_lan_di_muon": summary.get("late_count"),
                         "phut_di_muon": summary.get("late_minutes"), "ngay_vang": summary.get("absent_days"),
                         "ngay_thieu_cham_cong": summary.get("missing_punch_days"),
                         "nghi_phep_co_luong": summary.get("leave_paid_days"),
                         "nghi_khong_luong": summary.get("leave_unpaid_days")},
            "ngay_can_chu_y": notable[-_limit(args, 15):]}


def payslip_info(actor: Actor, args: dict) -> dict:
    slips = live_client.get(actor, "eoffice", "/api/payroll/my-slips")["data"]
    month = str(args.get("month") or "")
    rows = []
    for s in slips:
        period = s.get("period") or {}
        ky = f"{period.get('year')}-{int(period.get('month') or 0):02d}"
        if not month or ky == month:
            rows.append({"ky_luong": ky, "luong_co_ban": _vnd(s.get("base_salary")),
                         "tong_thu_nhap": _vnd(s.get("gross_income")), "phu_cap": _vnd(s.get("allowance_amount")),
                         "tien_tang_ca": _vnd(s.get("ot_amount")), "thuong": _vnd(s.get("bonus_amount")),
                         "bao_hiem": _vnd(s.get("insurance_amount")), "thue_tncn": _vnd(s.get("pit_amount")),
                         "phat": _vnd(s.get("penalty_amount")), "khau_tru_khac": _vnd(s.get("deduction_amount")),
                         "thuc_linh": _vnd(s.get("net_pay")),
                         "ngay_cong_tinh_luong": s.get("paid_days"), "ngay_cong_chuan": s.get("standard_days")})
    if not rows:
        return {"thong_bao": "Không có phiếu lương đã duyệt cho kỳ này"}
    return {"phieu_luong_cua_toi": rows[:_limit(args, 3, 12)]}


def my_notifications(actor: Actor, args: dict) -> dict:
    limit = _limit(args)
    body = live_client.get(actor, "notification", "/api/v1/notifications", {"limit": 50})
    rows = body["data"]
    if args.get("unread_only"):
        rows = [r for r in rows if not r.get("read_at")]
    return {"so_chua_doc": (body.get("meta") or {}).get("unread_count"),
            "danh_sach": [{"tieu_de": r.get("title"), "noi_dung": r.get("body"), "trang_thai": r.get("status"),
                           "ngay": _day(r.get("created_at")), "da_doc": bool(r.get("read_at"))} for r in rows[:limit]]}


# ---------- bán hàng: giao hàng, báo giá, hóa đơn, trả hàng ----------

def delivery_list(actor: Actor, args: dict) -> dict:
    limit = _limit(args)
    status, start, end = args.get("status"), args.get("start_date"), args.get("end_date")
    local = bool(status or start or end)
    body = live_client.get(actor, "sales", "/api/deliveries",
                           {"search": args.get("search"), "per_page": _PAGE if local else limit})
    rows = [r for r in body["data"]
            if (not status or r.get("status") == status) and _in_range(r.get("request_date"), start, end)]

    def shape(r: dict) -> dict:
        return {**_pick(r, "request_number", "order_number", "customer_name", "warehouse_name", "status",
                        "salesperson", "shipping_address"),
                "ngay_yeu_cau": _day(r.get("request_date")), "ngay_giao_du_kien": _day(r.get("expected_delivery_date"))}

    return _listing(rows, _total(body), limit, shape, filtered_locally=local)


def quotation_list(actor: Actor, args: dict) -> dict:
    limit = _limit(args)
    start, end = args.get("start_date"), args.get("end_date")
    local = bool(start or end)
    body = live_client.get(actor, "sales", "/api/quotations", {
        "search": args.get("search"), "status": args.get("status"), "per_page": _PAGE if local else limit})
    rows = [r for r in body["data"] if _in_range(r.get("quotation_date"), start, end)]

    def shape(r: dict) -> dict:
        return {**_pick(r, "quotation_number", "customer_code", "customer_name", "status", "total_amount",
                        "items_count", "created_by", "approved_by"),
                "ngay_bao_gia": _day(r.get("quotation_date"))}

    return _listing(rows, _total(body), limit, shape, filtered_locally=local)


def sales_invoice_list(actor: Actor, args: dict) -> dict:
    kind = args.get("kind") or "sales"
    limit = _limit(args)
    search, start, end = args.get("search"), args.get("start_date"), args.get("end_date")
    if kind == "sales":
        # API hóa đơn bán không có bộ lọc: lọc trên các hóa đơn mới nhất
        local = bool(search or start or end)
        body = live_client.get(actor, "sales", "/api/invoices", {"per_page": _PAGE if local else limit})
        rows = [r for r in body["data"]
                if _matches(r, search, ("invoice_number", "delivery_request_number", "created_by"))
                and _in_range(r.get("invoice_date"), start, end)]
        return _listing(rows, _total(body), limit, lambda r: {
            **_pick(r, "invoice_number", "delivery_request_number", "total_amount", "warehouse_status",
                    "accounting_status", "created_by", "payment_terms"),
            "ngay_hoa_don": _day(r.get("invoice_date"))}, filtered_locally=local)

    path = "/api/vat-invoices" if kind == "vat" else "/api/vat-invoices/unbilled-items"
    date_field = "invoice_date" if kind == "vat" else "issue_date"
    local = bool(start or end)
    body = live_client.get(actor, "sales", path, {"search": search, "per_page": _PAGE if local else limit})
    rows = [r for r in body["data"] if _in_range(r.get(date_field), start, end)]
    if kind == "vat":
        shape = lambda r: {**_pick(r, "invoice_number", "invoice_series", "sales_invoice_number", "order_number",
                                   "customer_name", "customer_tax_code", "subtotal", "vat_total", "total_amount"),
                           "ngay_hoa_don": _day(r.get("invoice_date"))}
    else:
        shape = lambda r: {**_pick(r, "invoice_number", "order_number", "customer_name", "sku", "product_name",
                                   "remaining_invoice_quantity", "total_amount", "salesperson_name"),
                           "ngay_xuat_kho": _day(r.get("issue_date"))}
    return _listing(rows, _total(body), limit, shape, filtered_locally=local)


def sales_return_list(actor: Actor, args: dict) -> dict:
    kind = args.get("kind") or "request"
    limit = _limit(args)
    status = args.get("status")
    path = "/api/sale-return-requests" if kind == "request" else "/api/sale-returns"
    body = live_client.get(actor, "sales", path, {"search": args.get("search"), "per_page": _PAGE})
    rows = [r for r in body["data"]
            if (not status or r.get("status") == status)
            and _matches(r, args.get("search"), ("request_number", "return_number", "customer_name", "invoice_number"))]
    return _listing(rows, _total(body), limit, lambda r: {
        **_pick(r, "request_number", "return_number", "invoice_number", "order_number", "customer_name", "status",
                "reason", "total_amount"),
        "ngay_tao": _day(r.get("created_at"))}, filtered_locally=True)


# ---------- kế toán: sổ quỹ, sổ ngân hàng, chứng từ ----------

def cash_bank_book(actor: Actor, args: dict) -> dict:
    book = args.get("book") or "cash"
    limit = _limit(args)
    search, start, end = args.get("search"), args.get("start_date"), args.get("end_date")
    if book == "voucher":
        body = live_client.get(actor, "finance", "/api/vouchers")
        rows = [r for r in body["data"]
                if _matches(r, search, ("voucher_number", "party_name", "party_code", "description"))
                and _in_range(r.get("voucher_date"), start, end)]
        rows.sort(key=lambda r: (_day(r.get("voucher_date")) or "", r.get("id") or 0), reverse=True)
        return _listing(rows, len(rows), limit, lambda r: {
            **_pick(r, "voucher_number", "voucher_type", "party_name", "total_amount", "status", "description",
                    "created_by_name"),
            "ngay": _day(r.get("voucher_date"))})

    body = live_client.get(actor, "finance", f"/api/{book}-book")
    period = [r for r in body["data"] if _in_range(r.get("voucher_date"), start, end)]
    matched = [r for r in period if _matches(r, search, ("voucher_number", "party_name", "description"))]
    out = {"so": "sổ quỹ tiền mặt" if book == "cash" else "sổ tiền gửi ngân hàng",
           "ghi_chu_pham_vi": "Quỹ/tài khoản đang hoạt động đầu tiên, chỉ chứng từ đã ghi sổ",
           "tong_thu": _vnd(sum(float(r.get("receipt") or 0) for r in matched)),
           "tong_chi": _vnd(sum(float(r.get("payment") or 0) for r in matched)),
           "so_chung_tu": len(matched),
           "giao_dich_moi_nhat": [{**_pick(r, "voucher_number", "party_name", "description"),
                                   "thu": _vnd(r.get("receipt")), "chi": _vnd(r.get("payment")),
                                   "so_du": _vnd(r.get("balance")),
                                   "ngay": _day(r.get("voucher_date"))} for r in reversed(matched[-limit:])]}
    if period:
        first = period[0]
        out["so_du_dau_ky"] = _vnd(float(first["balance"]) - float(first.get("receipt") or 0)
                                   + float(first.get("payment") or 0))
        out["so_du_cuoi_ky"] = _vnd(period[-1]["balance"])
    elif not (start or end):
        out["so_du_cuoi_ky"] = _vnd((body.get("summary") or {}).get("closing_balance"))
    return out


# ---------- mua hàng ----------

# kind -> (đường dẫn, trường ngày, trường trạng thái, các trường hiển thị)
_PURCHASE = {
    "requisition": ("requisitions", "request_date", "approval_status",
                    ("code", "approval_status", "order_status", "priority", "reason")),
    "return": ("returns", "created_at", "status", ("code", "po_code", "status", "reason", "total_amount")),
    "invoice": ("invoices", "invoice_date", "status",
                ("code", "po_code", "goods_receipt_code", "supplier_invoice_number", "grand_total", "status",
                 "matching_status")),
    "receipt": ("receipts", "received_at", "status",
                ("code", "po_code", "delivery_note_number", "status", "inventory_sync_status")),
    "inquiry": ("inquiries/requests", "created_at", "status", ("code", "customer_name", "status")),
}


def purchase_document_list(actor: Actor, args: dict) -> dict:
    kind = args.get("kind") or "requisition"
    path, date_field, status_field, fields = _PURCHASE[kind]
    limit = _limit(args)
    status, search = args.get("status"), args.get("search")
    start, end = args.get("start_date"), args.get("end_date")
    rows = live_client.get(actor, "purchase", f"/api/v1/purchase/{path}")["data"]
    names = _supplier_names(actor) if rows and "supplier_id" in rows[0] else {}

    rows = [r for r in ({**r, "nha_cung_cap": names.get(r.get("supplier_id"))} for r in rows)
            if (not status or unaccent(str(r.get(status_field) or "")) == unaccent(status))
            and _matches(r, search, ("code", "po_code", "nha_cung_cap", "customer_name", "supplier_invoice_number"))
            and _in_range(r.get(date_field), start, end)]
    rows.sort(key=lambda r: (_day(r.get(date_field)) or "", r.get("id") or 0), reverse=True)

    def shape(r: dict) -> dict:
        out = {**_pick(r, *fields, "nha_cung_cap"), "ngay": _day(r.get(date_field))}
        if items := r.get("items"):
            out["so_dong_hang"] = len(items)
            out["hang"] = [_pick(i, "sku", "product_name", "quantity_requested", "quantity_invoiced",
                                 "quantity_received", "quantity") for i in items[:3]]
        return out

    return _listing(rows, len(rows), limit, shape)


# ---------- kho: giữ chỗ, danh sách kho ----------

def warehouse_list(actor: Actor, args: dict) -> dict:
    data = live_client.get(actor, "inventory", "/api/v1/inventory/warehouses")["data"]
    return {"danh_sach_kho": [_pick(w, "code", "name", "location", "is_active", "can_sell", "total_on_hand",
                                    "total_available") for w in data]}


def stock_reservations(actor: Actor, args: dict) -> dict:
    sku, document = args.get("sku"), args.get("document_number")
    if not (sku or document):
        return {"loi": "Cần mã SKU hoặc số chứng từ (hóa đơn/đơn hàng) để tra giữ chỗ"}
    limit = _limit(args)
    params: dict = {"documentId": document, "pageSize": limit}
    product = None
    if sku:
        found = live_client.get(actor, "catalog", "/api/products", {"search": sku, "per_page": 20})["data"]
        product = next((p for p in found if str(p.get("sku", "")).lower() == sku.lower()), None)
        if not product:
            return {"loi": f"Không tìm thấy sản phẩm có SKU {sku}"}
        params["productId"] = product["id"]
    body = live_client.get(actor, "inventory", "/api/v1/inventory/reservations/transactions", params)
    out: dict = {"lich_su_giu_cho": [
        {**_pick(r, "warehouse_name", "document_type", "document_id", "quantity_delta", "balance_after", "notes"),
         "ngay": _day(r.get("created_at"))} for r in body["data"]]}
    if product:
        current = live_client.get(actor, "inventory", "/api/v1/inventory/reservations",
                                  {"productId": product["id"]})["data"]
        out["san_pham"] = {"sku": product.get("sku"), "ten": product.get("designation")}
        out["dang_giu_cho"] = [{"kho": r.get("warehouse_name"), "so_luong": r.get("quantity")}
                               for r in current if r.get("quantity")]
    return out


# ---------- nhân sự, giá ----------

def staff_directory(actor: Actor, args: dict) -> dict:
    if args.get("what") == "departments":
        data = live_client.get(actor, "identity", "/api/departments")["data"]
        return {"phong_ban": [{**_pick(d, "code", "name", "manager_name", "manager_email"),
                               "so_nhan_vien": d.get("users_count")} for d in data]}
    limit = _limit(args)
    department = args.get("department")
    rows = [r for r in live_client.get(actor, "identity", "/api/users")["data"]
            if r.get("is_active") and _matches(r, args.get("search"), ("name", "email", "employee_code"))
            and _matches(r, department, ("department_name", "department_code"))]
    return _listing(rows, len(rows), limit, lambda r: {
        **_pick(r, "employee_code", "name", "email", "department_name", "line_manager_name"),
        "vai_tro": [x.get("name") for x in r.get("roles") or []]})


def product_price_history(actor: Actor, args: dict) -> dict:
    data = live_client.get(actor, "catalog", "/api/products/price-history", {"sku": args.get("sku")})["data"]
    product = data.get("product") or {}
    histories = data.get("histories") or []
    return {"san_pham": {"sku": product.get("sku"), "ten": product.get("designation"),
                         "gia_niem_yet_hien_tai": _vnd(product.get("gross_price"))},
            "so_lan_doi_gia": len(histories),
            "lich_su": [{k: _vnd(v) if k.endswith("_price") else v
                         for k, v in h.items() if k not in ("id", "product_id", "updated_at") and v is not None}
                        for h in histories[:_limit(args)]]}
