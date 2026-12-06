"""Phân hệ Tài chính & Công nợ: công nợ phải thu, rủi ro tín dụng, đề xuất xử lý nợ."""
from __future__ import annotations

from datetime import timedelta

from ...domain.models import Actor
from ...infrastructure import ml
from .common import Filters, as_of, db, money

def receivables_report(actor: Actor, args: dict) -> dict:
    con = db()
    today = as_of(con).isoformat()
    mode = args.get("mode", "top_debtors")
    top_n = min(int(args.get("top_n") or 10), 25)
    f = Filters()
    f.like("c.name || ' ' || c.code", args.get("customer"))
    f.eq("c.type", args.get("customer_type"))
    base = f"from receivable r join dim_customer c on c.id = r.customer_id where r.outstanding > 0{f.where}"
    total = con.execute(f"select sum(r.outstanding), sum(case when r.due_date < ? then r.outstanding end), "
                        f"count(distinct r.customer_id) {base}", [today, *f.args]).fetchone()
    result = {"ngay_du_lieu": today, "tong_cong_no": money(total[0]), "qua_han": money(total[1]),
              "so_khach_con_no": total[2]}
    if mode == "aging":
        buckets = con.execute(f"""select
            sum(case when r.due_date >= ? then r.outstanding end),
            sum(case when datediff(?, r.due_date) between 1 and 30 then r.outstanding end),
            sum(case when datediff(?, r.due_date) between 31 and 60 then r.outstanding end),
            sum(case when datediff(?, r.due_date) between 61 and 90 then r.outstanding end),
            sum(case when datediff(?, r.due_date) > 90 then r.outstanding end) {base}""",
                              [today] * 5 + f.args).fetchone()
        result["tuoi_no"] = dict(zip(["trong_han", "qua_han_1_30", "qua_han_31_60", "qua_han_61_90", "qua_han_tren_90"],
                                     map(money, buckets)))
        return result
    overdue_only = mode == "overdue"
    rows = con.execute(f"""select c.code, c.name, c.type, sum(r.outstanding) debt,
            sum(case when r.due_date < ? then r.outstanding end) overdue,
            max(datediff(?, r.due_date)) max_days, count(*) invoices, min(r.due_date) oldest_due
            {base} group by c.id {'having overdue > 0' if overdue_only else ''}
            order by {'overdue' if overdue_only else 'debt'} desc limit ?""", [today, today, *f.args, top_n]).fetchall()
    result["dong"] = [{"ma": r["code"], "khach": r["name"], "loai": r["type"], "con_no": money(r["debt"]),
                       "qua_han": money(r["overdue"]), "qua_han_lau_nhat_ngay": max(0, int(r["max_days"] or 0)),
                       "so_hoa_don": r["invoices"], "han_som_nhat": r["oldest_due"]} for r in rows]
    return result

def credit_risk_radar(actor: Actor, args: dict) -> dict:
    risk_level = args.get("risk_level", "all")
    limit = min(int(args.get("limit") or 10), 30)
    data = ml.get_credit_risk()

    summary = data.get("summary", {})
    records = data.get("high_risk_receivables", [])

    if risk_level != "all":
        records = [r for r in records if r.get("risk_level") == risk_level]

    records = records[:limit]

    return {
        "tong_quan": {
            "tong_cong_no": money(summary.get("total_receivable", 0)),
            "tong_gia_tri_xuat_hoa_don": money(summary.get("total_invoiced", 0)),
            "da_thanh_toan": money(summary.get("total_paid", 0)),
            "ty_le_thu_hoi": f"{summary.get('recovery_rate_pct', 0)}%",
            "no_qua_han_tren_60_ngay": money(summary.get("overdue_over_60_days_amount", 0)),
            "no_qua_han_30_60_ngay": money(summary.get("overdue_30_60_days_amount", 0)),
            "so_hoa_don_nguy_co_cao": summary.get("high_risk_invoices_count", 0),
        },
        "bo_loc": risk_level,
        "danh_sach_rui_ro": [
            {
                "ma_khach": r["customer_code"],
                "ten_khach": r["customer_name"],
                "tinh": r["province"],
                "sdt": r["phone"],
                "hoa_don": r["invoice_number"],
                "ngay_den_han": r["due_date"],
                "so_ngay_qua_han": r["overdue_days"],
                "so_tien_con_no": money(r["outstanding"]),
                "han_muc_tin_dung": money(r["credit_limit"]),
                "muc_do_rui_ro": r["risk_level_name"],
            }
            for r in records
        ],
    }

def suggest_credit_action(actor: Actor, args: dict) -> dict:
    action_type = args.get("action_type", "all")
    limit = min(int(args.get("limit") or 10), 25)
    data = ml.get_credit_risk()
    records = data.get("high_risk_receivables", [])

    actions = []
    for r in records:
        overdue_days = r.get("overdue_days", 0)
        debt = r.get("outstanding", 0)
        limit_val = r.get("credit_limit", 0)
        ratio = (debt / limit_val * 100) if limit_val > 0 else 0

        if overdue_days >= 60:
            category = "escalate_legal"
            action = "Chuyển Pháp chế & Kế toán trưởng thu hồi nợ"
            measures = "1. Gửi công văn thông báo nợ quá hạn lần cuối; 2. Tạm dừng xuất mọi đơn hàng mới; 3. Lập hồ sơ xử lý pháp lý nếu không thanh toán trong 7 ngày."
        elif overdue_days >= 30 or ratio > 100:
            category = "block_orders"
            action = "Khóa hạn mức tín dụng & Chuyển sang COD"
            measures = "1. Tự động chặn duyệt đơn trả sau; 2. Yêu cầu thanh toán tối thiểu 50% số nợ quá hạn; 3. Đơn mới bắt buộc thu tiền ngay khi giao (COD)."
        else:
            category = "reminder"
            action = "Đôn đốc công nợ định kỳ"
            measures = "1. Gửi bảng đối chiếu công nợ qua email; 2. Kế toán gọi điện nhắc hạn thanh toán trước 3 ngày."

        if action_type != "all" and action_type != category:
            continue

        actions.append({
            "ma_khach": r["customer_code"],
            "ten_khach": r["customer_name"],
            "hoa_don": r["invoice_number"],
            "so_tien_no": money(debt),
            "han_muc": money(limit_val),
            "ty_le_no_tren_han_muc": f"{ratio:.0f}%" if limit_val > 0 else "Không hạn mức",
            "so_ngay_qua_han": overdue_days,
            "hanh_dong_de_xuat": action,
            "bien_phap_cu_the": measures,
        })

    return {
        "so_khoan_can_xu_ly": len(actions),
        "danh_sach_hanh_dong": actions[:limit],
        "ghi_chu": "Biện pháp đề xuất dựa trên quy chế tín dụng ERP và số ngày quá hạn thực tế.",
    }


def credit_risk_precheck(actor: Actor, args: dict) -> dict:
    """Thẩm định tín dụng trước khi duyệt/xuất kho cho một mã khách hàng đầy đủ và giá trị đơn hàng dự kiến."""
    raw_code = (args.get("customer_code") or "").strip()
    if not raw_code:
        return {"loi": "Vui lòng cung cấp chính xác MÃ KHÁCH HÀNG ĐẦY ĐỦ để thẩm định tín dụng (ví dụ: DI-14998)."}

    proposed = max(float(args.get("proposed_order_amount") or 0), 0.0)
    con = db()
    today = as_of(con).isoformat()
    cust = con.execute(
        "select id, code, name, type, credit_limit, status from dim_customer where lower(code) = lower(?) limit 1",
        [raw_code],
    ).fetchone()
    if not cust:
        return {"loi": f"Không tìm thấy khách hàng có mã chính xác '{raw_code}'."}

    rec = con.execute("""
        select coalesce(sum(outstanding), 0) total_debt,
               coalesce(sum(case when due_date < ? then outstanding else 0 end), 0) overdue_debt,
               coalesce(max(case when due_date < ? then datediff(?, due_date) else 0 end), 0) max_overdue_days,
               count(*) open_invoices
        from receivable
        where customer_id = ? and outstanding > 0
    """, [today, today, today, cust["id"]]).fetchone()

    total_debt = float(rec["total_debt"] or 0)
    overdue_debt = float(rec["overdue_debt"] or 0)
    max_days = int(rec["max_overdue_days"] or 0)
    credit_limit = float(cust["credit_limit"] or 0)
    post_debt = total_debt + proposed
    utilization = round(post_debt / credit_limit * 100.0, 1) if credit_limit > 0 else 0.0

    if max_days >= 60:
        decision, reason = "BLOCK_LEGAL", f"Có nợ quá hạn nghiêm trọng ({max_days} ngày). Dừng xuất hàng và chuyển pháp chế thu hồi."
    elif max_days >= 30 or (credit_limit > 0 and post_debt > credit_limit):
        decision = "BLOCK_COD"
        reason = "Quá hạn >= 30 ngày hoặc tổng nợ sau đơn vượt hạn mức tín dụng. Chuyển thanh toán COD hoặc yêu cầu thu hồi ít nhất 50% nợ quá hạn."
    elif overdue_debt > 0 or utilization >= 85.0:
        decision = "REQUIRE_APPROVAL"
        reason = "Có hóa đơn quá hạn nhẹ hoặc tỷ lệ sử dụng hạn mức >= 85%. Cần Kế toán trưởng xem xét duyệt."
    else:
        decision = "APPROVE"
        reason = "Hạn mức tín dụng an toàn, không có nợ quá hạn."

    return {
        "ngay_du_lieu": today,
        "khach_hang": {"ma": cust["code"], "ten": cust["name"], "phan_hang": cust["type"], "trang_thai": cust["status"]},
        "tin_dung": {
            "han_muc": money(credit_limit),
            "du_no_hien_tai": money(total_debt),
            "no_qua_han": money(overdue_debt),
            "so_ngay_qua_han_lon_nhat": max_days,
            "so_hoa_don_chua_tat_toan": int(rec["open_invoices"] or 0),
            "gia_tri_don_du_kien": money(proposed),
            "du_no_sau_don": money(post_debt),
            "ty_le_su_dung_han_muc": f"{utilization}%" if credit_limit > 0 else "Chưa cấp hạn mức",
        },
        "quyet_dinh_de_xuat": decision,
        "ly_do": reason,
    }


def cash_flow_forecast_30d(actor: Actor, args: dict) -> dict:
    """Dự báo dòng tiền vào (thu công nợ hóa đơn đến hạn) và ra (thanh toán PO sắp về) trong 30 ngày tới theo từng tuần."""
    con = db()
    today = as_of(con)
    today_str = today.isoformat()
    end_30 = (today + timedelta(days=30)).isoformat()

    inflows = con.execute(
        "select due_date, outstanding from receivable where outstanding > 0 and due_date between ? and ?",
        [today_str, end_30],
    ).fetchall()
    overdue_total = float(con.execute(
        "select coalesce(sum(outstanding), 0) from receivable where outstanding > 0 and due_date < ?",
        [today_str],
    ).fetchone()[0] or 0)
    outflows = con.execute("""
        select expected_date, (qty_ordered - qty_received) * unit_cost amount, currency
        from fact_po_line
        where status in ('Approved', 'PartiallyReceived')
          and expected_date between ? and ?
          and currency != 'USD'
    """, [today_str, end_30]).fetchall()

    weeks = []
    for idx in range(4):
        w_start = today + timedelta(days=idx * 7)
        w_end = today + timedelta(days=min((idx + 1) * 7 - 1, 30))
        ws, we = w_start.isoformat(), w_end.isoformat()
        w_in = sum(float(r["outstanding"] or 0) for r in inflows if ws <= (r["due_date"] or "") <= we)
        w_out = sum(float(r["amount"] or 0) for r in outflows if ws <= (r["expected_date"] or "") <= we)
        weeks.append({
            "tuan": f"Tuần {idx + 1} ({ws} → {we})",
            "dong_tien_vao_du_kien": money(w_in),
            "dong_tien_ra_du_kien": money(w_out),
            "dong_tien_rong": money(w_in - w_out),
        })

    total_in = sum(float(r["outstanding"] or 0) for r in inflows)
    total_out = sum(float(r["amount"] or 0) for r in outflows)
    return {
        "ngay_du_lieu": today_str,
        "chu_ky": f"{today_str} → {end_30}",
        "tong_thu_du_kien_30_ngay": money(total_in),
        "tong_chi_po_du_kien_30_ngay": money(total_out),
        "dong_tien_rong_30_ngay": money(total_in - total_out),
        "cong_no_qua_han_can_thu_hoi_bo_sung": money(overdue_total),
        "theo_tuan": weeks,
        "ghi_chu": "Dòng tiền vào tính theo ngày đến hạn hóa đơn (receivable); dòng tiền ra tính theo PO VND mở dự kiến nhận hàng. Chưa quy đổi các PO ngoại tệ USD.",
    }


def ledger_subledger_reconcile(actor: Actor, args: dict) -> dict:
    """Đối soát chéo số liệu kho (TK 156: bảng tồn vs tổng thẻ kho) và công nợ phải thu (TK 131: receivable vs trạng thái tất toán)."""
    con = db()
    today = as_of(con).isoformat()

    inv_row = con.execute("""
        select coalesce(sum(coalesce(k.on_hand, 0) * coalesce(p.cost_price, 0)), 0) stock_val,
               coalesce(sum(coalesce(k.on_hand, 0)), 0) stock_qty
        from dim_product p left join stock k on k.product_id = p.id
    """).fetchone()
    move_row = con.execute("""
        select coalesce(sum(m.delta * coalesce(p.cost_price, 0)), 0) move_val,
               coalesce(sum(m.delta), 0) move_qty
        from stock_move m join dim_product p on p.id = m.product_id
    """).fetchone()
    rec_row = con.execute("""
        select coalesce(sum(amount), 0) total_invoiced,
               coalesce(sum(paid), 0) total_paid,
               coalesce(sum(outstanding), 0) total_outstanding,
               coalesce(sum(abs((amount - paid) - outstanding)), 0) formula_diff
        from receivable
    """).fetchone()

    stock_val, move_val = float(inv_row["stock_val"] or 0), float(move_row["move_val"] or 0)
    stock_qty, move_qty = int(inv_row["stock_qty"] or 0), int(move_row["move_qty"] or 0)
    rec_diff = float(rec_row["formula_diff"] or 0)

    return {
        "ngay_du_lieu": today,
        "doi_soat_ton_kho_tk156": {
            "gia_tri_so_ton": money(stock_val),
            "gia_tri_cong_don_the_kho": money(move_val),
            "chenh_lech_gia_tri": money(stock_val - move_val),
            "chenh_lech_so_luong": stock_qty - move_qty,
            "trang_thai": "KHỚP" if stock_qty == move_qty else "CÓ CHÊNH LỆCH",
        },
        "doi_soat_cong_no_tk131": {
            "tong_phai_thu_phat_sinh": money(rec_row["total_invoiced"]),
            "da_thanh_toan": money(rec_row["total_paid"]),
            "con_phai_thu": money(rec_row["total_outstanding"]),
            "sai_lech_cong_thuc": money(rec_diff),
            "trang_thai": "KHỚP" if rec_diff < 1.0 else "CÓ CHÊNH LỆCH",
        },
        "ghi_chu": "Đối soát trên kho phân tích giữa số dư tồn kho và sổ cái thẻ kho, đồng thời kiểm tra cân bằng công nợ (Phát sinh - Đã thu = Còn phải thu).",
    }
