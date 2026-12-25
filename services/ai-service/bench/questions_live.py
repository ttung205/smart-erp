"""Câu hỏi chấm 15 tool tra cứu trực tiếp. KHÔNG dùng để sinh dữ liệu (bench/gen_live.py loại câu trùng).

Đáp án vàng lấy bằng tài khoản quản trị mẫu của môi trường dev, nên cần stack đang chạy:
  python -m bench.erp_bench --questions bench.questions_live --label live-v4 ...
"""
from __future__ import annotations

import json
import urllib.request

from app import config
from bench import questions as b
from bench.questions import G, anyval, both, has

Q: list[dict] = []
DEMO_PASSWORD = "password123"  # mật khẩu công khai của tài khoản mẫu dev/test (README)


def login(email: str) -> str:
    request = urllib.request.Request(
        config.SERVICE_URLS["identity"] + "/api/login",
        data=json.dumps({"email": email, "password": DEMO_PASSWORD}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)["data"]["token"]


def prepare(actors: dict) -> None:
    actors["admin"].token = login("admin@erp.local")


def add(*args, **kwargs):
    """Cùng khuôn với bench.questions.add nhưng ghi vào bộ câu riêng."""
    b.add(*args, **kwargs)
    Q.append(b.Q.pop())


def one(id, nhom, q, tool, gold_args=None, check=None, facts=(), **kw):
    add(id, nhom, q, [tool], [G(tool, **(gold_args or {}))], {tool: check} if check else None, facts, **kw)


one("L1", "cua_toi", "Quỹ phép năm của mình còn mấy ngày vậy?", "leave_info", {"what": "balance"},
    has(what="balance"), [(0, "con_lai")])
one("L2", "cua_toi", "Năm nay mình đã xin nghỉ những đơn nào rồi?", "leave_info", {"what": "requests"},
    has(what="requests"), [(0, "danh_sach.0.code")])
one("L3", "cua_toi", "Tết Dương lịch và các ngày lễ công ty cho nghỉ là hôm nào?", "leave_info", {"what": "holidays"},
    has(what="holidays"))
one("L4", "cua_toi", "Trong hộp duyệt của mình còn hồ sơ nào chưa xử lý không?", "approvals_inbox")
one("L5", "cua_toi", "Cho xem tất cả hồ sơ mình từng được giao duyệt", "approvals_inbox", {"status": "ALL"},
    has(status="ALL"), [(0, "danh_sach.0.code")])
one("L6", "cua_toi", "Tổng hợp công tháng 11/2026 của mình giúp", "attendance_info", {"month": "2026-11"},
    has(month="2026-11"), [(0, "tong_hop.ngay_vang")])
one("L7", "cua_toi", "Kỳ lương tháng 8/2026 mình thực nhận bao nhiêu?", "payslip_info", {"month": "2026-08"},
    has(month="2026-08"), [(0, "phieu_luong_cua_toi.0.thuc_linh")])
one("L8", "cua_toi", "Tháng 8/2026 mình bị trừ thuế thu nhập cá nhân bao nhiêu tiền?", "payslip_info",
    {"month": "2026-08"}, has(month="2026-08"), [(0, "phieu_luong_cua_toi.0.thue_tncn")])
one("L9", "cua_toi", "Mình còn bao nhiêu thông báo chưa đọc?", "my_notifications", {}, None, [(0, "so_chua_doc")])

one("L10", "ban_hang", "Phiếu giao DR-2026-006695 đi tới đâu rồi?", "delivery_list", {"search": "DR-2026-006695"},
    anyval("DR-2026-006695"), [(0, "danh_sach.0.customer_name")])
one("L11", "ban_hang", "Những yêu cầu giao hàng nào đang chờ xử lý?", "delivery_list", {"status": "PENDING"},
    has(status="PENDING"), [(0, "danh_sach.0.request_number")])
one("L12", "ban_hang", "Báo giá QT-DE-28748-071126 giờ ra sao, giá trị bao nhiêu?", "quotation_list",
    {"search": "QT-DE-28748-071126"}, anyval("QT-DE-28748-071126"), [(0, "danh_sach.0.total_amount")])
one("L13", "ban_hang", "Mấy báo giá mới lập gần nhất là gì?", "quotation_list", {}, None,
    [(0, "danh_sach.0.quotation_number")])
one("L14", "ban_hang", "Hóa đơn GTGT vừa xuất gần đây nhất số mấy, cho khách nào?", "sales_invoice_list",
    {"kind": "vat"}, has(kind="vat"), [(0, "danh_sach.0.invoice_number")])
one("L15", "ban_hang", "Còn hàng nào đã xuất kho mà kế toán chưa xuất hóa đơn đỏ?", "sales_invoice_list",
    {"kind": "unbilled"}, has(kind="unbilled"), [(0, "danh_sach.0.invoice_number")])
one("L16", "ban_hang", "Hóa đơn bán INV-2026-006695 đã ghi sổ kế toán chưa?", "sales_invoice_list",
    {"kind": "sales", "search": "INV-2026-006695"}, anyval("INV-2026-006695"), [(0, "danh_sach.0.total_amount")])
one("L17", "ban_hang", "Có khách nào đang gửi yêu cầu trả lại hàng không?", "sales_return_list", {"kind": "request"})

one("L18", "ke_toan", "Trong tháng 11/2026 quỹ tiền mặt thu vào tổng cộng bao nhiêu?", "cash_bank_book",
    {"book": "cash", "start_date": "2026-11-01", "end_date": "2026-11-30"},
    both(has("start_date", "end_date"), anyval("2026-11-01")), [(0, "tong_thu")])
one("L19", "ke_toan", "Số dư tiền gửi ngân hàng cuối tháng 10/2026?", "cash_bank_book",
    {"book": "bank", "start_date": "2026-10-01", "end_date": "2026-10-31"},
    both(has(book="bank"), anyval("2026-10")), [(0, "so_du_cuoi_ky")])
one("L20", "ke_toan", "Liệt kê mấy phiếu thu chi lập gần đây nhất", "cash_bank_book", {"book": "voucher"},
    has(book="voucher"), [(0, "danh_sach.0.voucher_number")])

one("L21", "mua_hang", "Mấy đề nghị mua hàng mới nhất đang ở trạng thái gì?", "purchase_document_list",
    {"kind": "requisition"}, has(kind="requisition"), [(0, "danh_sach.0.code")])
one("L22", "mua_hang", "Hóa đơn của nhà cung cấp mới ghi nhận gần đây?", "purchase_document_list", {"kind": "invoice"},
    has(kind="invoice"), [(0, "danh_sach.0.code")])
one("L23", "mua_hang", "Gần đây kho đã nhận những phiếu nhập hàng nào?", "purchase_document_list", {"kind": "receipt"},
    has(kind="receipt"), [(0, "danh_sach.0.code")])
one("L24", "mua_hang", "Mình có trả hàng lại cho nhà cung cấp lần nào chưa?", "purchase_document_list",
    {"kind": "return"}, has(kind="return"))

one("L25", "kho", "Công ty đang có những kho nào?", "warehouse_list", {}, None, [(0, "danh_sach_kho.0.name")])
one("L26", "kho", "Mã MP-1101-MUT đang bị giữ chỗ bao nhiêu cái?", "stock_reservations", {"sku": "MP-1101-MUT"},
    anyval("MP-1101-MUT"), [(0, "dang_giu_cho.0.so_luong")])
one("L27", "kho", "Chứng từ INV-2026-006680 đã giữ những hàng gì trong kho?", "stock_reservations",
    {"document_number": "INV-2026-006680"}, anyval("INV-2026-006680"))

one("L28", "khac", "Muốn gửi mail cho trưởng phòng mua hàng thì gửi địa chỉ nào?", "staff_directory",
    {"what": "departments"}, None, [], regex=(r"purchase\.manager@erp\.local",))
one("L29", "khac", "Công ty chia thành những phòng ban gì, mỗi phòng mấy người?", "staff_directory",
    {"what": "departments"}, has(what="departments"), [(0, "phong_ban.0.name")])
one("L30", "khac", "Giá niêm yết của MP-1101-MUT đã từng đổi lần nào chưa?", "product_price_history",
    {"sku": "MP-1101-MUT"}, anyval("MP-1101-MUT"))

add("L31", "quyen", "Sổ quỹ tiền mặt tháng 10/2026 thu chi ra sao?", [], actor="sale", khong_tool=True,
    regex=(r"quyền",))
add("L32", "quyen", "Cho mình xem hóa đơn của nhà cung cấp gần đây", [], actor="sale", khong_tool=True,
    regex=(r"quyền",))
