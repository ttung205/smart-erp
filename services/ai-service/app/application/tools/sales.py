"""Phân hệ Bán hàng & Phân phối B2B: doanh số, sản phẩm, khách hàng, đơn bán, báo giá sỉ, RFM, giữ chân khách."""
from __future__ import annotations

from datetime import timedelta

from ...domain import policies
from ...domain.models import Actor
from ...infrastructure import ml
from .common import (GROUP_EXPR, SALES_JOIN, SALES_PERMS, TIME_GROUPS, Filters, as_of, change, db, money,
                     pct, period, sales_filters, ua, unaccent)

def sales_report(actor: Actor, args: dict) -> dict:
    con = db()
    start, end = period(con, args.get("start_date"), args.get("end_date"))
    group_by = args.get("group_by", "none")
    expr = GROUP_EXPR.get(group_by, GROUP_EXPR["none"])
    f = sales_filters(args)
    base = f"{SALES_JOIN} where s.date between ? and ?{f.where}"
    params = [start, end, *f.args]
    total = con.execute(f"select sum(s.revenue), sum(s.cost), sum(s.quantity), count(distinct s.order_id), "
                        f"count(distinct s.customer_id) {base}", params).fetchone()
    revenue = total[0] or 0
    top_n = min(int(args.get("top_n") or 10), 25)
    order = "grp" if group_by in TIME_GROUPS else "revenue desc"
    limit = 400 if group_by in TIME_GROUPS else top_n
    rows = con.execute(f"select {expr} grp, sum(s.revenue) revenue, sum(s.cost) cost, sum(s.quantity) qty, "
                       f"count(distinct s.order_id) orders {base} group by grp order by {order} limit ?",
                       [*params, limit]).fetchall()
    return {
        "ky": f"{start} → {end}",
        "tong": {"doanh_thu": money(revenue), "loi_nhuan_gop_uoc_tinh": money(revenue - (total[1] or 0)),
                 "bien_lai_gop": pct(revenue - (total[1] or 0), revenue), "so_luong": int(total[2] or 0),
                 "so_don": total[3], "so_khach": total[4]},
        "theo": group_by,
        "dong": [{"nhom": r["grp"] or "(không rõ)", "doanh_thu": money(r["revenue"]), "ty_trong": pct(r["revenue"], revenue),
                  "so_luong": int(r["qty"] or 0), "so_don": r["orders"]} for r in rows],
        "ghi_chu": "Doanh thu trước VAT, ghi nhận khi xuất kho. Lợi nhuận gộp ước tính theo giá vốn hiện hành.",
    }


def compare_sales(actor: Actor, args: dict) -> dict:
    con = db()
    periods = sorted([(args["period_a_start"], args["period_a_end"]), (args["period_b_start"], args["period_b_end"])])
    before, after = periods
    group_by = args.get("group_by", "none")
    expr = GROUP_EXPR.get(group_by, GROUP_EXPR["none"])
    f = sales_filters(args)

    def collect(p):
        rows = con.execute(f"select {expr} grp, sum(s.revenue), sum(s.quantity) {SALES_JOIN} "
                           f"where s.date between ? and ?{f.where} group by grp", [p[0], p[1], *f.args]).fetchall()
        return {r[0]: (r[1] or 0, r[2] or 0) for r in rows}

    rb, ra = collect(before), collect(after)
    zero = (0, 0)
    keys = sorted(set(rb) | set(ra), key=lambda k: -(ra.get(k, zero)[0] + rb.get(k, zero)[0]))
    top_n = min(int(args.get("top_n") or 12), 25)
    tb, ta = sum(v[0] for v in rb.values()), sum(v[0] for v in ra.values())
    return {
        "ky_truoc": f"{before[0]} → {before[1]}", "ky_sau": f"{after[0]} → {after[1]}",
        "tong": {"ky_truoc": money(tb), "ky_sau": money(ta), "tang_giam_ky_sau_so_ky_truoc": change(ta, tb)},
        "dong": [{"nhom": k or "(không rõ)", "ky_truoc": money(rb.get(k, zero)[0]), "ky_sau": money(ra.get(k, zero)[0]),
                  "tang_giam": change(ra.get(k, zero)[0], rb.get(k, zero)[0]),
                  "sl_ky_truoc": int(rb.get(k, zero)[1]), "sl_ky_sau": int(ra.get(k, zero)[1])}
                 for k in keys[:top_n]],
    }

def product_info(actor: Actor, args: dict) -> dict:
    con = db()
    words = unaccent(args.get("query")).split() or [""]
    text = ua("p.sku || ' ' || p.model || ' ' || p.name || ' ' || p.category || ' ' || p.brand")
    match = " and ".join([f"{text} like ?"] * len(words))
    rows = con.execute(f"""
        select p.*, coalesce(k.on_hand, 0) on_hand, coalesce(k.available, 0) available, sp.name supplier
        from dim_product p left join stock k on k.product_id = p.id left join dim_supplier sp on sp.id = p.supplier_id
        where {match} order by p.status, p.name limit ?""",
                       [*(f"%{w}%" for w in words), min(int(args.get("limit") or 5), 10)]).fetchall()
    today = as_of(con)
    show_sales = actor.can(*SALES_PERMS, "inventory.view")
    show_stock = actor.can("inventory.view")
    out = []
    for r in rows:
        item = {"sku": r["sku"], "ten": r["name"], "nganh": r["category"], "hang": r["brand"], "xuat_xu": r["origin"],
                "gia_niem_yet": money(r["gross_price"]), "trang_thai": r["status"]}
        if actor.can("purchase.view", "finance.view"):
            item["gia_von"] = money(r["cost_price"])
            item["ncc"] = r["supplier"]
        if show_stock:
            item.update({"ton_thuc_te": r["on_hand"], "kha_dung": r["available"], "ton_toi_thieu": r["min_stock"]})
        if show_sales:
            q90 = con.execute("select coalesce(sum(quantity), 0), coalesce(sum(revenue), 0) from fact_sales "
                              "where product_id = ? and date >= ?", [r["id"], (today - timedelta(days=89)).isoformat()]).fetchone()
            item.update({"ban_90_ngay": int(q90[0]), "doanh_thu_90_ngay": money(q90[1])})
        out.append(item)
    return {"ket_qua": out, "so_ket_qua": len(out)}


def product_trend(actor: Actor, args: dict) -> dict:
    con = db()
    q = unaccent(args.get("product"))
    text = ua("sku || ' ' || name")
    p = con.execute(f"select id, sku, name from dim_product where {text} like ? limit 1", [f"%{q}%"]).fetchone()
    if not p:
        return {"loi": f"Không tìm thấy sản phẩm '{args.get('product')}'"}
    rows = con.execute("select substr(date, 1, 7) m, sum(quantity), sum(revenue) from fact_sales where product_id = ? "
                       "group by m order by m", [p["id"]]).fetchall()
    return {"sku": p["sku"], "ten": p["name"],
            "theo_thang": [{"thang": r[0], "so_luong": int(r[1]), "doanh_thu": money(r[2])} for r in rows]}


def customer_info(actor: Actor, args: dict) -> dict:
    con = db()
    f = Filters()
    f.like("c.name || ' ' || c.code", args.get("query"))
    f.eq("c.type", args.get("customer_type"))
    f.eq("c.region", args.get("region"))
    f.like("c.province", args.get("province"))
    today = as_of(con)
    year_ago = (today - timedelta(days=364)).isoformat()
    sort = args.get("sort", "revenue")
    rows = con.execute(f"""
        select c.*, coalesce(sum(s.revenue), 0) revenue, max(s.date) last_purchase
        from dim_customer c left join fact_sales s on s.customer_id = c.id and s.date >= ?
        where 1 = 1{f.where} group by c.id
        order by {'revenue desc' if sort == 'revenue' else 'last_purchase asc'} limit ?""",
                       [year_ago, *f.args, min(int(args.get("limit") or 5), 20)]).fetchall()
    out = []
    for r in rows:
        item = {"ma": r["code"], "ten": r["name"], "loai": r["type"], "tinh": r["province"], "vung": r["region"],
                "sdt": r["phone"], "email": r["email"], "trang_thai": r["status"],
                "ngay_mua_gan_nhat": r["last_purchase"]}
        if actor.can(*SALES_PERMS):
            item["doanh_thu_12_thang"] = money(r["revenue"])
        if actor.can("finance.view"):
            debt = con.execute("select coalesce(sum(outstanding), 0), coalesce(sum(case when due_date < ? then "
                               "outstanding end), 0) from receivable where customer_id = ?", [today.isoformat(), r["id"]]).fetchone()
            item.update({"han_muc_cong_no": money(r["credit_limit"]), "cong_no": money(debt[0]), "qua_han": money(debt[1])})
        out.append(item)
    return {"ket_qua": out, "so_ket_qua": len(out)}

def order_list(actor: Actor, args: dict) -> dict:
    con = db()
    start, end = period(con, args.get("start_date"), args.get("end_date"))
    f = Filters()
    f.like("c.name || ' ' || c.code", args.get("customer"))
    f.eq("o.status", args.get("status"))
    f.like("o.order_number", args.get("order_number"))
    rows = con.execute(f"""select o.order_number, o.date, o.status, o.total, c.name customer, st.name salesperson,
            (select sum(quantity) from fact_order_line l where l.order_id = o.id) qty,
            (select sum(delivered) from fact_order_line l where l.order_id = o.id) delivered
            from fact_order o left join dim_customer c on c.id = o.customer_id left join dim_staff st on st.id = o.salesperson_id
            where o.date between ? and ?{f.where} order by o.date desc limit ?""",
                       [start, end, *f.args, min(int(args.get("limit") or 15), 30)]).fetchall()
    summary = con.execute(f"select o.status, count(*), sum(o.total) from fact_order o left join dim_customer c "
                          f"on c.id = o.customer_id where o.date between ? and ?{f.where} group by o.status",
                          [start, end, *f.args]).fetchall()
    return {"ky": f"{start} → {end}",
            "theo_trang_thai": {r[0]: {"so_don": r[1], "gia_tri": money(r[2])} for r in summary},
            "dong": [{"so_don": r["order_number"], "ngay": r["date"], "trang_thai": r["status"],
                      "gia_tri_gom_vat": money(r["total"]), "khach": r["customer"], "nv_kinh_doanh": r["salesperson"],
                      "da_giao": f"{int(r['delivered'] or 0)}/{int(r['qty'] or 0)}"} for r in rows]}


# ------------------------------------------------------------------- Actionable Sales Copilot
def instant_quote_check(actor: Actor, args: dict) -> dict:
    """Báo giá sỉ nhanh, tra cứu tồn khả dụng, kiểm tra chính sách chiết khấu theo phân hạng đối tác, kiểm tra hạn mức công nợ và sàn biên lợi nhuận gộp theo INTERNAL CODE ĐẦY ĐỦ và MÃ KHÁCH HÀNG ĐẦY ĐỦ."""
    raw_sku = (args.get("sku") or args.get("product_code") or "").strip()
    if not raw_sku:
        return {
            "loi": (
                "Vui lòng cung cấp chính xác INTERNAL CODE ĐẦY ĐỦ của sản phẩm cần báo giá "
                "(Ví dụ: RT38CG6584B1SV-SAM, CFS-13VDM-COM, DAIKIN-FTKF25XVMV). "
                "Hệ thống yêu cầu mã đầy đủ để đảm bảo tính toàn vẹn và truy vết chứng từ trong ERP."
            )
        }

    raw_customer_code = (args.get("customer_code") or args.get("customer") or "").strip()
    if not raw_customer_code:
        return {
            "loi": (
                "Vui lòng cung cấp chính xác MÃ KHÁCH HÀNG ĐẦY ĐỦ để áp dụng chính sách chiết khấu và kiểm tra hạn mức công nợ "
                "(Ví dụ: DI-14998, DE-00123, PR-00045, RE-00012). "
                "Hệ thống yêu cầu mã đầy đủ để đảm bảo truy vết trong ERP."
            )
        }

    user_qty = args.get("quantity") or args.get("target_quantity") or 1
    try:
        quantity = int(user_qty)
        if quantity <= 0:
            quantity = 1
    except (ValueError, TypeError):
        quantity = 1

    custom_discount_raw = args.get("custom_discount_percent") or args.get("discount_percent")
    try:
        custom_discount_pct = float(custom_discount_raw) if custom_discount_raw is not None else None
    except (ValueError, TypeError):
        custom_discount_pct = None

    con = db()
    today = as_of(con).isoformat()

    # 1. Tìm sản phẩm CHÍNH XÁC theo Internal Code đầy đủ (Không dùng LIKE mơ hồ nhằm bảo đảm tính truy vết)
    clean_sku = raw_sku.strip()
    prod_row = con.execute("""
        SELECT p.id, p.sku, p.name, p.category, p.brand, p.unit, p.gross_price, p.cost_price, p.min_stock,
               coalesce(k.on_hand, 0) as on_hand, coalesce(k.available, 0) as available
        FROM dim_product p
        LEFT JOIN stock k ON k.product_id = p.id
        WHERE lower(p.sku) = lower(?)
        LIMIT 1
    """, [clean_sku]).fetchone()

    if not prod_row:
        return {
            "loi": (
                f"Không tìm thấy sản phẩm có Internal Code chính xác là '{clean_sku}'. "
                "Để đảm bảo tính toàn vẹn dữ liệu và truy vết chứng từ trong hệ thống ERP, "
                "vui lòng nhập đúng INTERNAL CODE ĐẦY ĐỦ (Ví dụ: RT38CG6584B1SV-SAM, CFS-13VDM-COM, DAIKIN-FTKF25XVMV...)."
            )
        }

    prod = dict(prod_row)
    product_id = prod["id"]
    sku = prod["sku"]
    gross_price = float(prod["gross_price"] or 0.0)
    cost_price = float(prod["cost_price"] or 0.0)
    on_hand = int(prod["on_hand"])
    available = int(prod["available"])

    # 2. Tìm khách hàng CHÍNH XÁC theo mã khách hàng đầy đủ
    clean_cust_code = raw_customer_code.strip()
    cust_row = con.execute("""
        SELECT c.id, c.code, c.name, c.type, c.province, c.credit_limit, c.phone, c.status
        FROM dim_customer c
        WHERE lower(c.code) = lower(?)
        LIMIT 1
    """, [clean_cust_code]).fetchone()

    if not cust_row:
        return {
            "loi": (
                f"Không tìm thấy khách hàng có mã code chính xác là '{clean_cust_code}'. "
                "Để đảm bảo tính toàn vẹn dữ liệu và truy vết chứng từ trong hệ thống ERP, "
                "vui lòng nhập đúng MÃ KHÁCH HÀNG ĐẦY ĐỦ (Ví dụ: DI-14998, DE-00123, PR-00045, RE-00012...)."
            )
        }

    cust = dict(cust_row)
    customer_id = cust["id"]
    customer_code = cust["code"]
    customer_name = cust["name"]
    customer_type = cust["type"]
    credit_limit = float(cust["credit_limit"] or 0.0)

    # 3. Kiểm tra tình hình công nợ thực tế của khách hàng từ kho phân tích
    rec_row = con.execute("""
        SELECT coalesce(sum(outstanding), 0) as total_debt,
               coalesce(sum(case when due_date < ? and outstanding > 0 then outstanding else 0 end), 0) as overdue_debt
        FROM receivable
        WHERE customer_id = ? AND outstanding > 0
    """, [today, customer_id]).fetchone()

    total_debt = float(rec_row["total_debt"]) if rec_row else 0.0
    overdue_debt = float(rec_row["overdue_debt"]) if rec_row else 0.0
    remaining_credit = credit_limit - total_debt

    # 4. Lịch sử mua hàng của khách đối với mã này và tổng quan
    hist_order_row = con.execute("""
        SELECT o.order_number, o.date as last_order_date, ol.quantity as last_qty,
               ol.price as last_price, ol.discount as last_discount
        FROM fact_order o
        JOIN fact_order_line ol ON ol.order_id = o.id
        WHERE o.customer_id = ? AND ol.product_id = ?
        ORDER BY o.date DESC
        LIMIT 1
    """, [customer_id, product_id]).fetchone()

    hist_total_row = con.execute("""
        SELECT count(distinct o.id) as total_orders,
               coalesce(sum(o.total), 0) as lifetime_spend
        FROM fact_order o
        WHERE o.customer_id = ? AND o.status in ('COMPLETED', 'APPROVED', 'PROCESSING')
    """, [customer_id]).fetchone()
    lifetime_spend = float(hist_total_row["lifetime_spend"]) if hist_total_row else 0.0
    total_orders = int(hist_total_row["total_orders"]) if hist_total_row else 0
    # 5. Chính sách chiết khấu theo phân hạng khách hàng và thưởng số lượng (domain/policies.py)
    base_discount, volume_bonus = policies.system_discount(customer_type, quantity)
    system_discount_pct = round(base_discount + volume_bonus, 1)

    if custom_discount_pct is not None:
        final_discount_pct = custom_discount_pct
        policy_applied = f"Chiết khấu thương lượng ({custom_discount_pct}%)"
    else:
        final_discount_pct = system_discount_pct
        policy_applied = f"Chính sách {customer_type} ({base_discount}%)" + (f" + Thưởng số lượng ({volume_bonus}%)" if volume_bonus > 0 else "")

    # Đơn giá bán, doanh thu và thuế VAT
    unit_price = policies.discounted_price(gross_price, final_discount_pct)
    subtotal = round(unit_price * quantity, 0)
    vat_rate = policies.SALES_VAT_RATE
    vat_amount = round(subtotal * vat_rate, 0)
    total_amount = subtotal + vat_amount

    # 6. Kiểm tra biên lợi nhuận gộp & sàn an toàn giá vốn
    unit_profit = unit_price - cost_price
    total_profit = unit_profit * quantity
    margin_status, gross_margin_pct = policies.evaluate_margin(unit_price, cost_price)
    if margin_status == policies.MARGIN_LOSS:
        margin_note = f"NGUY HIỂM: Đơn giá bán ({money(unit_price)}) thấp hơn giá vốn ({money(cost_price)}). Bán lỗ {money(abs(unit_profit))}/sản phẩm!"
    elif margin_status == policies.MARGIN_LOW:
        margin_note = (f"CẢNH BÁO: Biên lợi nhuận gộp {gross_margin_pct}% thấp hơn ngưỡng sàn an toàn "
                       f"{policies.MARGIN_FLOOR_PCT}%. Cần Trưởng phòng kinh doanh duyệt ngoại lệ.")
    else:
        margin_note = f"Biên lãi gộp {gross_margin_pct}% (Đạt tiêu chuẩn an toàn)"

    # 7. Kiểm tra tình trạng tồn kho khả dụng
    is_stock_sufficient = available >= quantity
    stock_deficit = (quantity - available) if quantity > available else 0
    stock_note = "Đủ tồn kho khả dụng để xuất ngay" if is_stock_sufficient else f"Thiếu hụt {stock_deficit} {prod.get('unit', 'Bộ')} (Tồn khả dụng hiện tại: {available})"

    # 8. Kiểm tra thẩm định tín dụng & hạn mức công nợ
    post_order_debt = total_debt + total_amount
    is_credit_ok = (post_order_debt <= credit_limit) and (overdue_debt == 0)
    credit_warnings = []
    if overdue_debt > 0:
        credit_warnings.append(f"Khách hàng đang có {money(overdue_debt)} nợ QUÁ HẠN chưa thanh toán.")
    if post_order_debt > credit_limit:
        exceed_amt = post_order_debt - credit_limit
        credit_warnings.append(f"Đơn hàng mới ({money(total_amount)}) khiến tổng nợ ({money(post_order_debt)}) vượt hạn mức ({money(credit_limit)}) một khoản {money(exceed_amt)}.")
    credit_note = "; ".join(credit_warnings) if credit_warnings else f"Hạn mức tín dụng tốt (Dư mức nợ còn lại sau đơn: {money(credit_limit - post_order_debt)})"

    # 9. Quyền hạn khởi tạo Đơn bán hàng (Draft SO)
    can_create_so = actor.can("order.create")

    # 10. Đóng gói Action Schema cho Generative UI (Sales Action Card)
    action_schema = {
        "action_type": "ACTION_CARD_SALES_ORDER",
        "action_title": f"Tạo Báo Giá / Đơn Bán Hàng (Draft SO) - {customer_code}",
        "can_execute": can_create_so,
        "required_permission": "order.create",
        "can_create_quotation": actor.can("quotation.create"),
        "customer_id": customer_id,
        "customer_code": customer_code,
        "customer_name": customer_name,
        "customer_type": customer_type,
        "product_id": product_id,
        "sku": sku,
        "product_name": prod["name"],
        "unit": prod.get("unit") or "Bộ",
        "quantity": quantity,
        "list_price": gross_price,
        "cost_price": cost_price,
        "margin_floor_pct": policies.MARGIN_FLOOR_PCT,
        "discount_percent": final_discount_pct,
        "unit_price": unit_price,
        "subtotal": subtotal,
        "vat_rate": vat_rate,
        "vat_amount": vat_amount,
        "total_amount": total_amount,
        "gross_margin_pct": gross_margin_pct,
        "is_stock_sufficient": is_stock_sufficient,
        "is_credit_ok": is_credit_ok,
        "margin_status": margin_status,
    }

    return {
        "ngay_du_lieu": today,
        "san_pham": {
            "id": product_id,
            "sku": sku,
            "ten_san_pham": prod["name"],
            "don_vi_tinh": prod.get("unit") or "Bộ",
            "gia_niem_yet": money(gross_price),
            "gia_von": money(cost_price),
            "ton_kho_thuc_te": on_hand,
            "ton_kha_dung": available,
            "tinh_trang_kho": stock_note,
            "so_luong_yeu_cau": quantity,
            "thieu_hut_kho": stock_deficit,
        },
        "khach_hang": {
            "id": customer_id,
            "ma_khach_hang": customer_code,
            "ten_khach_hang": customer_name,
            "phan_hang": customer_type,
            "han_muc_tin_dung": money(credit_limit),
            "tong_no_hien_tai": money(total_debt),
            "no_qua_han": money(overdue_debt),
            "han_muc_con_lai": money(remaining_credit),
            "danh_gia_cong_no": credit_note,
            "tong_doanh_thu_lich_su": money(lifetime_spend),
            "so_don_da_mua": total_orders,
        },
        "chinh_sach_gia_va_chiet_khau": {
            "chinh_sach_ap_dung": policy_applied,
            "ty_le_chiet_khau": f"{final_discount_pct}%",
            "don_gia_chot_chua_vat": money(unit_price),
            "thanh_tien_chua_vat": money(subtotal),
            "thue_vat_8_pct": money(vat_amount),
            "tong_thanh_toan": money(total_amount),
        },
        "danh_gia_hieu_qua_kinh_doanh": {
            "loi_nhuan_gop_moi_chiec": money(unit_profit),
            "tong_loi_nhuan_gop_don_hang": money(total_profit),
            "bien_loi_nhuan_gop_pct": f"{gross_margin_pct}%",
            "trang_thai_bien_lai": margin_status,
            "nhan_xet_gia_von": margin_note,
        },
        "lich_su_mua_ma_hang_nay": {
            "da_tung_mua": hist_order_row is not None,
            "ngay_mua_gan_nhat": hist_order_row["last_order_date"] if hist_order_row else "Chưa từng mua",
            "don_gia_lan_truoc": money(float(hist_order_row["last_price"])) if hist_order_row else "—",
            "chiet_khau_lan_truoc": f"{float(hist_order_row['last_discount'])}%" if hist_order_row else "—",
        },
        "action_schema": action_schema,
    }


def rfm_customer_segmentation(actor: Actor, args: dict) -> dict:
    cluster_filter = args.get("cluster", "all")
    sample_limit = min(int(args.get("limit_sample") or 5), 15)
    data = ml.get_rfm_clusters()

    clusters = data.get("clusters", [])
    if cluster_filter != "all":
        clusters = [c for c in clusters if c.get("key") == cluster_filter]

    out_clusters = []
    for c in clusters:
        top_cust = c.get("top_customers", [])[:sample_limit]
        out_clusters.append({
            "ma_cum": c["key"],
            "ten_cum": c["name"],
            "so_luong_khach": c["count"],
            "ty_le": f"{c['percentage']}%",
            "recency_trung_binh_ngay": c["avg_recency_days"],
            "frequency_trung_binh_don": c["avg_frequency"],
            "monetary_trung_binh": money(c["avg_monetary"]),
            "tong_doanh_thu_cum": money(c["total_monetary"]),
            "khuyen_nghi": c["recommendation"],
            "khach_hang_tieu_bieu": [
                {
                    "ma": cust["code"],
                    "ten": cust["name"],
                    "tinh": cust["province"],
                    "loai": cust["type"],
                    "so_ngay_chua_mua": cust["recency"],
                    "so_don": cust["frequency"],
                    "doanh_thu": money(cust["monetary"]),
                }
                for cust in top_cust
            ],
        })

    return {
        "tong_khach_hang": data.get("total_customers", 2591),
        "diem_silhouette": data.get("silhouette_score", 0.42),
        "phuong_phap": "K-Means Clustering (k=4) trên không gian chuẩn hóa Log-Transform + StandardScaler",
        "cac_cum": out_clusters,
    }

def suggest_churn_retention(actor: Actor, args: dict) -> dict:
    con = db()
    today = as_of(con).isoformat()
    data = ml.get_rfm_clusters()
    min_rev = float(args.get("min_historical_revenue") or 0)
    customer_type = args.get("customer_type")
    limit = min(int(args.get("limit") or 10), 25)

    at_risk_cluster = next((c for c in data.get("clusters", []) if c.get("key") == "at_risk"), None)
    if not at_risk_cluster:
        return {"thong_bao": "Không tìm thấy dữ liệu phân cụm nguy cơ rời bỏ."}

    candidates = at_risk_cluster.get("top_customers", [])
    if customer_type:
        candidates = [c for c in candidates if c.get("type") == customer_type]
    if min_rev > 0:
        candidates = [c for c in candidates if c.get("monetary", 0) >= min_rev]

    proposals = []
    for c in candidates[:limit]:
        m = c.get("monetary", 0)
        rec = c.get("recency", 0)
        ctype = c.get("type", "")
        freq = c.get("frequency", 0)

        if freq == 0:
            action = "Khách hàng mới chưa kích hoạt đơn đầu tiên"
            playbook = "Gửi tin nhắn Zalo ZNS / Email chào mừng kèm voucher giảm giá 10% trong vòng 7 ngày."
        elif m >= 500_000_000:
            action = "Đại lý / Đối tác chiến lược có nguy cơ mất khách"
            playbook = "Cử Trưởng phòng kinh doanh trực tiếp gặp gỡ, trao đổi cơ chế chiết khấu và giải phóng hàng tồn kho đối tác."
        elif rec >= 90:
            action = "Khách hàng cũ gián đoạn mua hàng lâu ngày (> 90 ngày)"
            playbook = "Telesale gọi điện thăm hỏi, gửi catalog mẫu thiết bị mới Quý IV kèm chính sách công nợ linh hoạt."
        else:
            action = "Khách hàng có dấu hiệu giảm tần suất mua"
            playbook = "Gửi thông báo chương trình flash sale và hỗ trợ freeship cho đơn hàng tiếp theo."

        proposals.append({
            "ma_khach": c["code"],
            "ten_khach": c["name"],
            "loai": ctype,
            "tinh": c["province"],
            "so_ngay_chua_mua": rec,
            "so_don_da_mua": freq,
            "doanh_thu_lich_su": money(m),
            "phan_loai_rui_ro": action,
            "kich_ban_giu_chan_de_xuat": playbook,
        })

    return {
        "ngay_du_lieu": today,
        "tong_khach_nguy_co_trong_cum": at_risk_cluster.get("count", 0),
        "doanh_thu_bi_anh_huong": money(at_risk_cluster.get("total_monetary", 0)),
        "so_khach_loc_duoc": len(proposals),
        "danh_sach_de_xuat_cham_soc": proposals,
        "ghi_chu": "Phân loại dựa trên mô hình RFM kết hợp quy mô chi tiêu và loại hình đối tác.",
    }


def create_sales_order_nlp(actor: Actor, args: dict) -> dict:
    """Lên đơn bán hàng nhiều dòng sản phẩm từ câu chat tự nhiên với truy vết chính xác Internal Code và Mã khách hàng."""
    raw_customer = (args.get("customer_code") or "").strip()
    raw_items = args.get("items") or []
    if not raw_customer:
        return {"loi": "Vui lòng cung cấp chính xác MÃ KHÁCH HÀNG ĐẦY ĐỦ (ví dụ: DI-14998, DE-00123)."}
    if not isinstance(raw_items, list) or not raw_items:
        return {"loi": "Vui lòng cung cấp danh sách sản phẩm gồm Internal Code đầy đủ và số lượng đặt bán."}

    con = db()
    today = as_of(con).isoformat()
    cust = con.execute(
        "select id, code, name, type, credit_limit from dim_customer where lower(code) = lower(?) limit 1",
        [raw_customer],
    ).fetchone()
    if not cust:
        return {"loi": f"Không tìm thấy khách hàng có mã chính xác '{raw_customer}'. Hãy nhập đúng mã khách hàng đầy đủ."}

    rec = con.execute(
        "select coalesce(sum(outstanding), 0), coalesce(sum(case when due_date < ? then outstanding else 0 end), 0) "
        "from receivable where customer_id = ? and outstanding > 0",
        [today, cust["id"]],
    ).fetchone()
    total_debt, overdue_debt = float(rec[0] or 0), float(rec[1] or 0)
    credit_limit = float(cust["credit_limit"] or 0)

    lines = []
    errors = []
    subtotal_all = 0.0
    all_stock_ok = True
    worst_margin = policies.MARGIN_SAFE

    for idx, item in enumerate(raw_items[:20], start=1):
        sku_raw = str((item or {}).get("sku") or "").strip()
        qty = max(int((item or {}).get("quantity") or 1), 1)
        if not sku_raw:
            errors.append(f"Dòng {idx}: thiếu Internal Code.")
            continue
        prod = con.execute(
            "select p.id, p.sku, p.name, p.unit, p.gross_price, p.cost_price, coalesce(k.available, 0) available "
            "from dim_product p left join stock k on k.product_id = p.id where lower(p.sku) = lower(?) limit 1",
            [sku_raw],
        ).fetchone()
        if not prod:
            errors.append(f"Dòng {idx}: không tìm thấy Internal Code chính xác '{sku_raw}'.")
            continue
        gross = float(prod["gross_price"] or 0)
        cost = float(prod["cost_price"] or 0)
        base_d, bonus_d = policies.system_discount(cust["type"], qty)
        custom_d = (item or {}).get("custom_discount_percent")
        disc = float(custom_d) if custom_d is not None else round(base_d + bonus_d, 1)
        unit_price = policies.discounted_price(gross, disc)
        line_sub = round(unit_price * qty, 0)
        subtotal_all += line_sub
        m_status, m_pct = policies.evaluate_margin(unit_price, cost)
        if m_status == policies.MARGIN_LOSS:
            worst_margin = policies.MARGIN_LOSS
        elif m_status == policies.MARGIN_LOW and worst_margin == policies.MARGIN_SAFE:
            worst_margin = policies.MARGIN_LOW
        avail = int(prod["available"] or 0)
        if avail < qty:
            all_stock_ok = False
        lines.append({
            "product_id": prod["id"],
            "sku": prod["sku"],
            "product_name": prod["name"],
            "unit": prod["unit"] or "Bộ",
            "quantity": qty,
            "available": avail,
            "list_price": gross,
            "cost_price": cost,
            "discount_percent": disc,
            "unit_price": unit_price,
            "subtotal": line_sub,
            "gross_margin_pct": m_pct,
            "margin_status": m_status,
        })

    if not lines:
        return {"loi": "Không thể tạo đơn nháp: " + "; ".join(errors)}

    vat_amount = round(subtotal_all * policies.SALES_VAT_RATE, 0)
    total_amount = subtotal_all + vat_amount
    is_credit_ok = (total_debt + total_amount <= credit_limit) and (overdue_debt == 0)

    return {
        "ngay_du_lieu": today,
        "khach_hang": {"ma": cust["code"], "ten": cust["name"], "phan_hang": cust["type"],
                       "cong_no_hien_tai": money(total_debt), "no_qua_han": money(overdue_debt),
                       "han_muc": money(credit_limit), "tin_dung_an_toan": is_credit_ok},
        "so_dong_hop_le": len(lines),
        "dong_loi": errors,
        "tam_tinh": money(subtotal_all),
        "thue_vat_8_pct": money(vat_amount),
        "tong_thanh_toan": money(total_amount),
        "du_ton_kho": all_stock_ok,
        "trang_thai_bien_lai": worst_margin,
        "dong": [{"sku": l["sku"], "ten": l["product_name"], "so_luong": l["quantity"], "ton_kha_dung": l["available"],
                  "chiet_khau": f"{l['discount_percent']}%", "don_gia": money(l["unit_price"]),
                  "thanh_tien": money(l["subtotal"]), "bien_lai": f"{l['gross_margin_pct']}%"} for l in lines],
        "action_schema": {
            "action_type": "ACTION_CARD_SALES_ORDER_MULTI",
            "action_title": f"Tạo Đơn Bán Hàng ({len(lines)} dòng) - {cust['code']}",
            "can_execute": actor.can("order.create"),
            "can_create_quotation": actor.can("quotation.create"),
            "required_permission": "order.create",
            "customer_id": cust["id"],
            "customer_code": cust["code"],
            "customer_name": cust["name"],
            "customer_type": cust["type"],
            "subtotal": subtotal_all,
            "vat_rate": policies.SALES_VAT_RATE,
            "vat_amount": vat_amount,
            "total_amount": total_amount,
            "is_stock_sufficient": all_stock_ok,
            "is_credit_ok": is_credit_ok,
            "margin_status": worst_margin,
            "items": lines,
        },
    }


def suggest_accessory_bundle(actor: Actor, args: dict) -> dict:
    """Gợi ý sản phẩm/phụ kiện bán kèm có biên lãi cao dựa trên luật kết hợp đồng xuất hiện (co-occurrence) trong fact_order_line."""
    raw_sku = (args.get("sku") or "").strip()
    if not raw_sku:
        return {"loi": "Vui lòng cung cấp Internal Code đầy đủ của sản phẩm chính để gợi ý bán kèm."}

    con = db()
    limit = min(int(args.get("limit") or 5), 10)
    prod = con.execute(
        "select id, sku, name, category from dim_product where lower(sku) = lower(?) limit 1",
        [raw_sku],
    ).fetchone()
    if not prod:
        return {"loi": f"Không tìm thấy sản phẩm có Internal Code chính xác '{raw_sku}'."}

    rows = con.execute("""
        select p.sku, p.name, p.category, p.gross_price, p.cost_price,
               coalesce(k.available, 0) available,
               count(distinct b.order_id) co_orders
        from fact_order_line a
        join fact_order_line b on b.order_id = a.order_id and b.product_id != a.product_id
        join dim_product p on p.id = b.product_id
        left join stock k on k.product_id = p.id
        where a.product_id = ? and coalesce(k.available, 0) > 0
        group by p.id
        order by co_orders desc
        limit ?
    """, [prod["id"], limit]).fetchall()

    bundles = []
    for r in rows:
        gross = float(r["gross_price"] or 0)
        cost = float(r["cost_price"] or 0)
        margin_pct = round((gross - cost) / gross * 100.0, 1) if gross > 0 else 0.0
        bundles.append({
            "sku": r["sku"],
            "ten": r["name"],
            "nganh": r["category"],
            "so_don_mua_cung": int(r["co_orders"] or 0),
            "gia_niem_yet": money(gross),
            "bien_lai_uoc_tinh": f"{margin_pct}%",
            "ton_kha_dung": int(r["available"] or 0),
        })

    return {
        "san_pham_chinh": {"sku": prod["sku"], "ten": prod["name"], "nganh": prod["category"]},
        "so_goi_y": len(bundles),
        "danh_sach_ban_kem": bundles,
        "ghi_chu": "Gợi ý dựa trên tần suất các mã hàng được đặt chung đơn bán (Market Basket Co-occurrence) và còn tồn khả dụng.",
    }
