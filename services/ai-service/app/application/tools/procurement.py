"""Phân hệ Mua hàng & Nhà cung cấp: báo cáo mua, NCC, biến động giá mua, đặt mua nhanh, kế hoạch nhập kho."""
from __future__ import annotations

from datetime import date

from ...domain.models import Actor
from ...infrastructure import db as database
from ...infrastructure import ml
from .common import Filters, as_of, db, money, pct, period, stock_rows, ua, unaccent

def purchase_report(actor: Actor, args: dict) -> dict:
    con = db()
    today = as_of(con).isoformat()
    mode = args.get("mode", "open_orders")
    limit = min(int(args.get("limit") or 15), 30)
    f = Filters()
    f.like("sp.name || ' ' || sp.code", args.get("supplier"))
    f.like("p.sku || ' ' || p.name", args.get("product"))
    join = "from fact_po_line l join dim_supplier sp on sp.id = l.supplier_id join dim_product p on p.id = l.product_id"
    value = "sum(l.qty_ordered * l.unit_cost)"
    if mode in ("open_orders", "late_orders"):
        late = " and l.expected_date < ?" if mode == "late_orders" else ""
        params = [*f.args, *([today] if late else []), limit]
        rows = con.execute(f"""select l.po_code, l.date, l.expected_date, l.status, sp.name supplier, l.currency,
                {value} value, sum(l.qty_ordered - l.qty_received) pending, count(*) line_count
                {join} where l.status in ('Approved', 'PartiallyReceived'){f.where}{late}
                group by l.po_id order by l.expected_date limit ?""", params).fetchall()
        return {"ngay_du_lieu": today, "che_do": mode, "so_po": len(rows), "dong": [
            {"po": r["po_code"], "ngay_dat": r["date"], "du_kien_ve": r["expected_date"], "trang_thai": r["status"],
             "ncc": r["supplier"], "gia_tri": f"{r['value']:,.0f} USD" if r["currency"] == "USD" else money(r["value"]),
             "so_luong_chua_ve": int(r["pending"]), "so_dong": r["line_count"]} for r in rows]}
    start, end = period(con, args.get("start_date"), args.get("end_date"), default_days=365)
    rows = con.execute(f"""select sp.name supplier, sp.code, max(l.currency) currency, count(distinct l.po_id) pos,
            {value} value,
            avg(case when l.first_receipt is not null then datediff(l.first_receipt, l.date) end) lead_days,
            count(distinct case when l.first_receipt > l.expected_date then l.po_id end) late,
            count(distinct case when l.first_receipt is not null then l.po_id end) received
            {join} where l.date between ? and ?{f.where} group by sp.id
            order by {"1.0 * late / greatest(received, 1) desc" if args.get("sort") == "late_rate" else "value desc"} limit ?""",
                       [start, end, *f.args, limit]).fetchall()
    return {"ky": f"{start} → {end}", "che_do": "supplier_performance", "dong": [
        {"ncc": r["supplier"], "ma": r["code"], "so_po": r["pos"],
         "gia_tri_mua": f"{r['value']:,.0f} USD" if r["currency"] == "USD" else money(r["value"]),
         "lead_time_tb_ngay": round(r["lead_days"] or 0, 1), "ty_le_giao_tre": pct(r["late"], r["received"])} for r in rows]}


def supplier_info(actor: Actor, args: dict) -> dict:
    con = db()
    rows = con.execute(f"""select sp.*, (select count(*) from dim_product p where p.supplier_id = sp.id) products
        from dim_supplier sp where {ua("sp.name || ' ' || sp.code || ' ' || coalesce(sp.notes, '')")} like ?
        limit ?""", [f"%{unaccent(args.get('query'))}%", min(int(args.get("limit") or 5), 15)]).fetchall()
    return {"ket_qua": [{"ma": r["code"], "ten": r["name"], "loai": r["supplier_type"], "nhom": r["supplier_group"],
                         "dieu_khoan_thanh_toan": r["payment_terms"], "email": r["email"], "sdt": r["phone"],
                         "nguoi_lien_he": r["contact_person"], "ghi_chu": r["notes"], "so_ma_hang": r["products"]}
                        for r in rows]}

def purchase_price_variance_alert(actor: Actor, args: dict) -> dict:
    """Dòng PO có đơn giá lệch bất thường so với giá nhập bình quân (theo số lượng) 90 ngày trước ngày đặt."""
    con = db()
    start, end = period(con, args.get("start_date"), args.get("end_date"), default_days=30)
    threshold = abs(float(args.get("threshold_percent") or 5))
    direction = args.get("direction") or "increase"
    limit = min(int(args.get("limit") or 10), 30)
    f = Filters()
    f.like("sp.name || ' ' || sp.code", args.get("supplier"))
    f.like("p.sku || ' ' || p.name", args.get("product"))
    # Giá tham chiếu cùng sản phẩm, cùng tiền tệ, các PO đặt trong 90 ngày trước PO đang xét (không gồm chính nó)
    rows = con.execute(f"""
        select l.po_code, l.date, p.sku, p.name, sp.name supplier, sp.code supplier_code, l.currency,
               l.unit_cost, l.qty_ordered,
               (select sum(b.unit_cost * b.qty_ordered) / nullif(sum(b.qty_ordered), 0) from fact_po_line b
                 where b.product_id = l.product_id and b.currency = l.currency and b.date < l.date
                   and b.date >= date_format(date_sub(l.date, interval 90 day), '%Y-%m-%d')) baseline
        from fact_po_line l join dim_product p on p.id = l.product_id join dim_supplier sp on sp.id = l.supplier_id
        where l.date between ? and ?{f.where}""", [start, end, *f.args]).fetchall()

    alerts, no_baseline = [], 0
    for r in rows:
        if not r["baseline"]:
            no_baseline += 1
            continue
        variance = (float(r["unit_cost"]) - float(r["baseline"])) / float(r["baseline"]) * 100
        if abs(variance) < threshold or (direction == "increase" and variance < 0) or (direction == "decrease" and variance > 0):
            continue
        impact = (float(r["unit_cost"]) - float(r["baseline"])) * int(r["qty_ordered"])
        usd = r["currency"] == "USD"
        alerts.append((abs(impact), {
            "po": r["po_code"], "ngay_dat": r["date"], "sku": r["sku"], "ten": r["name"], "ncc": r["supplier"],
            "ma_ncc": r["supplier_code"], "so_luong": int(r["qty_ordered"]),
            "don_gia": f"{r['unit_cost']:,.2f} USD" if usd else money(r["unit_cost"]),
            "gia_tham_chieu_90_ngay": f"{r['baseline']:,.2f} USD" if usd else money(r["baseline"]),
            "chenh_lech": f"{variance:+.1f}%",
            "anh_huong_chi_phi": f"{impact:,.2f} USD" if usd else money(impact),
        }))
    alerts.sort(key=lambda item: item[0], reverse=True)
    return {
        "ky": f"{start} → {end}", "nguong": f"±{threshold:g}%",
        "chieu": {"increase": "tăng giá", "decrease": "giảm giá", "both": "cả hai chiều"}.get(direction, direction),
        "so_dong_po_trong_ky": len(rows), "so_canh_bao": len(alerts), "chua_co_gia_tham_chieu": no_baseline,
        "dong": [item for _, item in alerts[:limit]],
        "ghi_chu": "Giá tham chiếu = giá nhập bình quân theo số lượng của cùng sản phẩm, cùng tiền tệ trong 90 ngày "
                   "trước ngày đặt PO. Hệ thống chưa lưu hợp đồng khung nên không so với giá hợp đồng.",
    }

# ------------------------------------------------------------------- Actionable Procurement Copilot
def procurement_fast_order(actor: Actor, args: dict) -> dict:
    """Truy cứu lịch sử nguồn hàng, so sánh giá NCC và phân tích nhu cầu theo mô hình Machine Learning theo INTERNAL CODE ĐẦY ĐỦ của sản phẩm (và mã NCC đầy đủ nếu có) để đề xuất kế hoạch nhập kho nhanh kèm giao diện tương tác (Action Card)."""
    raw_sku = (args.get("sku") or args.get("product_code") or "").strip()
    if not raw_sku:
        return {
            "loi": "Vui lòng cung cấp chính xác Internal Code đầy đủ của sản phẩm cần đặt mua (Ví dụ: DAIKIN-FTKF25XVMV, RT38CG6584B1SV-SAM). Hệ thống yêu cầu mã đầy đủ để đảm bảo tính toàn vẹn và truy vết chứng từ trong ERP."
        }

    supplier_code_filter = (args.get("supplier_code") or args.get("supplier") or "").strip()

    user_qty = args.get("quantity") or args.get("target_quantity")
    try:
        custom_qty = int(user_qty) if user_qty is not None and int(user_qty) > 0 else None
    except (ValueError, TypeError):
        custom_qty = None

    con = db()
    today = as_of(con).isoformat()

    # 1. Tìm kiếm sản phẩm CHÍNH XÁC theo Internal Code đầy đủ (Không dùng LIKE mơ hồ nhằm bảo đảm tính truy vết)
    clean_sku = raw_sku.strip()
    prod_row = con.execute("""
        SELECT p.id, p.sku, p.name, p.category, p.brand, p.unit, p.gross_price, p.cost_price, p.min_stock,
               p.supplier_id as default_supplier_id,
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
                "vui lòng nhập đúng INTERNAL CODE ĐẦY ĐỦ (Ví dụ: DAIKIN-FTKF25XVMV, RT38CG6584B1SV-SAM, CFS-13VDM-COM...)."
            )
        }

    prod = dict(prod_row)
    product_id = prod["id"]
    sku = prod["sku"]
    available_stock = int(prod["available"])
    min_stock = int(prod["min_stock"] or 0)
    gross_price = float(prod["gross_price"] or 0.0)
    cost_price = float(prod["cost_price"] or 0.0)

    # 2. Kiểm tra hàng đang trên đường về từ các PO mở (Approved / PartiallyReceived)
    incoming_row = con.execute("""
        SELECT coalesce(sum(qty_ordered - qty_received), 0) as incoming_qty,
               min(expected_date) as next_arrival_date
        FROM fact_po_line
        WHERE product_id = ? AND status in ('Approved', 'PartiallyReceived')
    """, [product_id]).fetchone()
    incoming_qty = int(incoming_row["incoming_qty"]) if incoming_row else 0
    next_arrival = incoming_row["next_arrival_date"] if incoming_row else None

    # 3. Kéo insight từ mô hình Machine Learning (Holt-Winters + SCM Safety Stock)
    ml_insight = ml.get_sku_procurement_ml_insight(
        sku=sku,
        available_stock=available_stock,
        min_stock=min_stock
    )

    # 4. Truy vấn lịch sử các Nhà Cung Cấp từng giao mã hàng này
    po_rows = con.execute("""
        SELECT s.id as supplier_id, s.code as supplier_code, s.name as supplier_name,
               s.payment_terms, s.email, s.phone,
               po.unit_cost as latest_price, po.date as latest_order_date, po.po_code as latest_po_code,
               po.qty_ordered as latest_qty, po.currency
        FROM fact_po_line po
        JOIN dim_supplier s ON s.id = po.supplier_id
        WHERE po.product_id = ?
        ORDER BY po.date DESC
    """, [product_id]).fetchall()

    suppliers_list = []
    seen_suppliers = set()
    for r in po_rows:
        sup_id = r["supplier_id"]
        sup_code = r["supplier_code"]
        # Nếu có lọc theo mã NCC thì chỉ lấy đúng mã NCC đó
        if supplier_code_filter and sup_code.lower() != supplier_code_filter.lower():
            continue

        if sup_id not in seen_suppliers:
            seen_suppliers.add(sup_id)
            unit_price = float(r["latest_price"])
            currency = r["currency"] or "VND"
            # Biên lãi gộp kỳ vọng so với giá niêm yết (VND); giá nhập ngoại tệ thì không quy đổi được nên bỏ trống
            margin_pct = (round(((gross_price - unit_price) / gross_price) * 100, 1)
                          if gross_price > 0 and currency == "VND" else None)
            suppliers_list.append({
                "supplier_id": sup_id,
                "supplier_code": sup_code,
                "supplier_name": r["supplier_name"],
                "payment_terms": r["payment_terms"] or "Thỏa thuận",
                "phone": r["phone"] or "—",
                "currency": currency,
                "latest_price": unit_price,
                "latest_price_formatted": money(unit_price) if currency == "VND" else f"{unit_price:,.2f} {currency}",
                "expected_margin_pct": margin_pct,
                "latest_order_date": r["latest_order_date"],
                "latest_po_code": r["latest_po_code"],
                "latest_qty": int(r["latest_qty"]),
                "is_best_price": False,
            })
            if len(suppliers_list) >= 4:
                break

    # Nếu chưa từng có PO trong fact_po_line, lấy nhà cung cấp liên kết mặc định trong dim_supplier
    if not suppliers_list:
        if supplier_code_filter:
            def_sup = con.execute("""
                SELECT id, code, name, payment_terms, email, phone
                FROM dim_supplier
                WHERE lower(code) = lower(?)
            """, [supplier_code_filter]).fetchone()
        elif prod.get("default_supplier_id"):
            def_sup = con.execute("""
                SELECT id, code, name, payment_terms, email, phone
                FROM dim_supplier
                WHERE id = ?
            """, [prod["default_supplier_id"]]).fetchone()
        else:
            def_sup = None

        if def_sup:
            margin_pct = round(((gross_price - cost_price) / gross_price) * 100, 1) if gross_price > 0 else 0.0
            suppliers_list.append({
                "supplier_id": def_sup["id"],
                "supplier_code": def_sup["code"],
                "supplier_name": def_sup["name"],
                "payment_terms": def_sup["payment_terms"] or "Thỏa thuận",
                "phone": def_sup["phone"] or "—",
                "currency": "VND",
                "latest_price": cost_price,
                "latest_price_formatted": money(cost_price),
                "expected_margin_pct": margin_pct,
                "latest_order_date": "Chưa có đơn cũ",
                "latest_po_code": "—",
                "latest_qty": 0,
                "is_best_price": True,
            })

    if supplier_code_filter and not suppliers_list:
        return {
            "loi": f"Không tìm thấy dữ liệu nguồn hàng cho sản phẩm '{sku}' với Nhà Cung Cấp có mã code '{supplier_code_filter}'. Vui lòng kiểm tra lại mã NCC."
        }

    # Đánh dấu NCC có giá nhập tốt nhất, chỉ so giữa các NCC cùng tiền tệ (không có tỷ giá để quy đổi)
    for currency in {s["currency"] for s in suppliers_list}:
        same = [s for s in suppliers_list if s["currency"] == currency]
        min_price = min(s["latest_price"] for s in same)
        for s in same:
            s["is_best_price"] = s["latest_price"] == min_price

    # 5. Xác định số lượng đặt mua đề xuất
    ml_suggested_qty = ml_insight.get("suggested_procurement_qty", 0)
    final_default_qty = custom_qty if custom_qty is not None else (ml_suggested_qty if ml_suggested_qty > 0 else 10)
    default_supplier_id = suppliers_list[0]["supplier_id"] if suppliers_list else None
    default_supplier_code = suppliers_list[0]["supplier_code"] if suppliers_list else ""

    # Quyền tạo đơn mua PO
    can_create_po = actor.can("purchase.create")

    # 6. Đóng gói Action Schema cho Generative UI (Vue 3 Action Card) với ĐẦY ĐỦ MÃ CODE TRUY VẾT
    action_schema = {
        "action_type": "ACTION_CARD_PROCUREMENT",
        "action_title": f"Tạo Đơn Mua Hàng Nhanh (Draft PO) - {sku}",
        "can_execute": can_create_po,
        "required_permission": "purchase.create",
        "product_id": product_id,
        "sku": sku,
        "product_name": prod["name"],
        "unit": prod.get("unit") or "Bộ",
        "default_supplier_id": default_supplier_id,
        "default_supplier_code": default_supplier_code,
        "default_quantity": final_default_qty,
        "suggested_quantity": ml_suggested_qty,
        "suppliers": suppliers_list,
    }

    return {
        "ngay_du_lieu": today,
        "san_pham": {
            "id": product_id,
            "sku": sku,
            "ten_san_pham": prod["name"],
            "nganh_hang": prod.get("category"),
            "thuong_hieu": prod.get("brand"),
            "gia_niem_yet": money(gross_price),
            "gia_von_hien_hanh": money(cost_price),
            "ton_thuc_te": prod["on_hand"],
            "ton_kha_dung": available_stock,
            "ton_an_toan": min_stock,
            "hang_dang_ve": incoming_qty,
            "ngay_ve_du_kien": next_arrival,
        },
        "phan_tich_hoc_may_ml": {
            "toc_do_ban_ngay": ml_insight.get("daily_velocity", 0),
            "nhu_cau_du_bao_30_ngay": ml_insight.get("predicted_demand_30d", 0),
            "so_ngay_ton_dap_ung": ml_insight.get("coverage_days", 0),
            "so_luong_khuyen_nghi_nhap": ml_suggested_qty,
            "muc_do_cap_bach": ml_insight.get("urgency_label", "Bình thường"),
            "bien_loi_nhuan_lich_su": f"{ml_insight.get('historical_margin_pct', 0)}%",
            "loi_khuyen_kinh_doanh": ml_insight.get("recommendation_note", ""),
        },
        "danh_sach_nha_cung_cap": suppliers_list,
        "action_schema": action_schema,
    }

def suggest_restock_plan(actor: Actor, args: dict) -> dict:
    con = db()
    rows, today = stock_rows(con, args)
    urgency = args.get("urgency", "all")
    target_days = int(args.get("target_cover_days") or 45)
    limit = min(int(args.get("limit") or 10), 25)

    see_cost = actor.can("purchase.view", "finance.view")
    levels = {"urgent": (0, "Khẩn cấp (Tồn < 7 ngày hoặc hết hàng)"), "warning": (1, "Cảnh báo (Tồn 7 - 14 ngày)")}

    # (thứ tự mức độ, số ngày đủ bán, dòng nguồn, số lượng đề xuất)
    candidates = []
    for r in rows:
        rate, avail, incoming = r["rate"], r["available"], r["incoming"]
        if rate <= 0:
            continue
        cover = (avail + incoming) / rate
        level = "urgent" if avail <= 0 or cover < 7 else "warning" if cover < 15 else "safe"
        if level == "safe" or (urgency != "all" and level != urgency):
            continue
        needed = max(0, int(round(target_days * rate - avail - incoming)))
        min_stock = r["min_stock"] or 0
        if needed <= 0 and avail < min_stock:
            needed = int(min_stock - avail)
        if needed > 0:
            candidates.append((levels[level][0], cover, r, needed))
    candidates.sort(key=lambda c: (c[0], c[1]))
    shown = candidates[:limit]

    proposals = [{
        "sku": r["sku"], "ten": r["name"], "nganh": r["category"], "hang": r["brand"],
        "ton_kha_dung": int(r["available"]), "dang_ve": int(r["incoming"]),
        "toc_do_ban_ngay": round(r["rate"], 2), "so_ngay_du_ban": round(cover, 1),
        "muc_do": levels["urgent" if order == 0 else "warning"][1], "so_luong_de_xuat_nhap": needed,
        "don_gia_von": money(r["cost_price"] or 0) if see_cost else "—",
        "uoc_tinh_chi_phi": money(needed * (r["cost_price"] or 0)) if see_cost else "—",
        "nha_cung_cap": r["supplier"], "du_kien_giao_gan_nhat": r["next_arrival"] or "Chưa có đơn đang về",
    } for order, cover, r, needed in shown]
    total_cost = sum(needed * (r["cost_price"] or 0) for _, _, r, needed in candidates)

    result = {
        "ngay_du_lieu": today.isoformat(),
        "muc_tieu_du_tru_ngay": target_days,
        "tong_so_ma_can_nhap": len(candidates),
        "tong_chi_phi_uoc_tinh": money(total_cost) if see_cost else "—",
        "danh_sach_de_xuat": proposals,
        "ghi_chu": f"Hiển thị {len(proposals)}/{len(candidates)} mã hàng cần ưu tiên bổ sung kho. "
                   "Công thức: target_days * bán_bình_quân - (khả_dụng + đang_về).",
    }
    # Thẻ tạo PO cần đơn giá nhập, nên chỉ người xem được giá mua mới nhận thẻ
    if shown and actor.can("purchase.view"):
        result["action_schema"] = _restock_action_schema(con, actor, shown, today, target_days)
    return result


def _restock_action_schema(con: database.Connection, actor: Actor, shown: list, today: date, target_days: int) -> dict:
    """Gom các dòng đề xuất theo NCC (mỗi NCC một PO). Đơn giá và tiền tệ lấy từ dòng PO gần nhất của sản phẩm."""
    ids = [r["id"] for _, _, r, _ in shown]
    marks = ",".join("?" * len(ids))
    latest: dict[int, dict] = {}
    for line in con.execute(f"""select product_id, supplier_id, unit_cost, currency from fact_po_line
                                where product_id in ({marks}) order by date desc""", ids).fetchall():
        latest.setdefault(line["product_id"], dict(line))
    supplier_ids = sorted({line["supplier_id"] for line in latest.values()})
    suppliers = {}
    if supplier_ids:
        suppliers = {s["id"]: dict(s) for s in con.execute(
            f"select id, code, name, payment_terms from dim_supplier where id in ({','.join('?' * len(supplier_ids))})",
            supplier_ids).fetchall()}

    groups: dict[tuple, dict] = {}
    unassigned = []
    for order, cover, r, needed in shown:
        last = latest.get(r["id"])
        supplier = suppliers.get(last["supplier_id"]) if last else None
        if not supplier:
            # Chưa từng mua mã này: không biết NCC và giá nhập, người dùng phải lập PO thủ công
            unassigned.append({"sku": r["sku"], "product_name": r["name"], "suggested_quantity": needed})
            continue
        currency = last["currency"] or "VND"
        # PO chỉ có một tiền tệ: cùng NCC nhưng khác tiền tệ thì tách thành hai nhóm
        group = groups.setdefault((supplier["id"], currency), {
            "supplier_id": supplier["id"], "supplier_code": supplier["code"], "supplier_name": supplier["name"],
            "payment_terms": supplier["payment_terms"] or "Thỏa thuận", "currency": currency, "lines": []})
        group["lines"].append({
            "product_id": r["id"], "sku": r["sku"], "product_name": r["name"], "unit": r["unit"] or "Bộ",
            "suggested_quantity": needed, "unit_cost": float(last["unit_cost"] or 0),
            "urgency": "urgent" if order == 0 else "warning", "cover_days": round(cover, 1),
            "available": int(r["available"]), "incoming": int(r["incoming"])})

    return {
        "action_type": "ACTION_CARD_RESTOCK_PLAN",
        "action_title": "Kế hoạch nhập kho khuyến nghị",
        "can_execute": actor.can("purchase.create"),
        "required_permission": "purchase.create",
        "as_of": today.isoformat(),
        "target_cover_days": target_days,
        "groups": sorted(groups.values(), key=lambda g: -len(g["lines"])),
        "unassigned": unassigned,
    }


def supplier_scorecard_evaluate(actor: Actor, args: dict) -> dict:
    """Đánh giá xếp hạng KPI/SLA nhà cung cấp: đúng hạn (OTD), đủ số lượng (Fill Rate), Lead Time và điểm SLA thang 100."""
    con = db()
    start, end = period(con, args.get("start_date"), args.get("end_date"), default_days=365)
    limit = min(int(args.get("limit") or 10), 25)
    f = Filters()
    f.like("sp.name || ' ' || sp.code", args.get("supplier"))

    rows = con.execute(f"""
        select sp.id, sp.code, sp.name, max(l.currency) currency,
               count(distinct l.po_id) pos,
               sum(l.qty_ordered * l.unit_cost) value,
               sum(l.qty_ordered) total_ordered,
               sum(l.qty_received) total_received,
               avg(case when l.first_receipt is not null then datediff(l.first_receipt, l.date) end) lead_days,
               count(distinct case when l.first_receipt is not null and l.first_receipt <= l.expected_date then l.po_id end) on_time,
               count(distinct case when l.first_receipt is not null then l.po_id end) received_pos
        from fact_po_line l
        join dim_supplier sp on sp.id = l.supplier_id
        where l.date between ? and ?{f.where}
        group by sp.id
    """, [start, end, *f.args]).fetchall()

    cards = []
    for r in rows:
        received_pos = int(r["received_pos"] or 0)
        otd_rate = (int(r["on_time"] or 0) / received_pos * 100.0) if received_pos else 100.0
        ordered = int(r["total_ordered"] or 0)
        received = int(r["total_received"] or 0)
        fill_rate = min(100.0, (received / ordered * 100.0)) if ordered else 100.0
        lead = round(float(r["lead_days"] or 0.0), 1)
        lead_score = max(0.0, 100.0 - max(0.0, lead - 5.0) * 4.0)
        sla_score = round(otd_rate * 0.5 + fill_rate * 0.35 + lead_score * 0.15, 1)
        grade = "A (Xuất sắc)" if sla_score >= 85 else "B (Khá)" if sla_score >= 70 else "C (Cần cải thiện)" if sla_score >= 55 else "D (Rủi ro cao)"
        val = float(r["value"] or 0)
        cards.append((sla_score, {
            "ma_ncc": r["code"],
            "ten_ncc": r["name"],
            "so_po": int(r["pos"] or 0),
            "gia_tri_mua": f"{val:,.0f} USD" if r["currency"] == "USD" else money(val),
            "ty_le_giao_dung_han": f"{otd_rate:.1f}%",
            "ty_le_giao_du_hang": f"{fill_rate:.1f}%",
            "lead_time_tb_ngay": lead,
            "diem_sla": sla_score,
            "xep_hang": grade,
        }))

    sort_by = args.get("sort", "best")
    cards.sort(key=lambda item: item[0], reverse=(sort_by != "worst"))
    return {
        "ky": f"{start} → {end}",
        "so_ncc_danh_gia": len(cards),
        "dong": [c for _, c in cards[:limit]],
        "ghi_chu": "Điểm SLA = 50% Giao đúng hạn (OTD) + 35% Giao đủ số lượng (Fill Rate) + 15% Tốc độ giao (Lead Time).",
    }


def resolve_matching_discrepancy(actor: Actor, args: dict) -> dict:
    """Đối soát sai lệch 3 bên (PO ↔ Phiếu nhập kho GRN): phát hiện PO nhận thiếu, nhận dư hoặc chưa khớp sổ kho."""
    con = db()
    start, end = period(con, args.get("start_date"), args.get("end_date"), default_days=90)
    limit = min(int(args.get("limit") or 15), 30)
    f = Filters()
    f.like("l.po_code", args.get("po_code"))
    f.like("sp.name || ' ' || sp.code", args.get("supplier"))
    f.like("p.sku || ' ' || p.name", args.get("product"))

    rows = con.execute(f"""
        select l.po_code, l.date, l.expected_date, l.status, sp.code supplier_code, sp.name supplier,
               p.sku, p.name product_name, l.currency, l.qty_ordered, l.qty_received, l.unit_cost
        from fact_po_line l
        join dim_supplier sp on sp.id = l.supplier_id
        join dim_product p on p.id = l.product_id
        where l.date between ? and ?{f.where}
          and (l.qty_received != l.qty_ordered)
          and l.status not in ('Draft', 'Cancelled', 'Rejected')
        order by l.date desc
        limit ?
    """, [start, end, *f.args, limit]).fetchall()

    discrepancies = []
    total_gap_vnd = 0.0
    for r in rows:
        ordered = int(r["qty_ordered"] or 0)
        received = int(r["qty_received"] or 0)
        diff = received - ordered
        kind = "Nhận dư so với PO" if diff > 0 else ("Chưa nhập kho" if received == 0 else "Nhận thiếu so với PO")
        gap_val = abs(diff) * float(r["unit_cost"] or 0)
        if r["currency"] != "USD":
            total_gap_vnd += gap_val
        discrepancies.append({
            "po": r["po_code"],
            "ngay_dat": r["date"],
            "ncc": f"{r['supplier_code']} - {r['supplier']}",
            "sku": r["sku"],
            "ten_sp": r["product_name"],
            "trang_thai_po": r["status"],
            "sl_dat_po": ordered,
            "sl_thuc_nhan_grn": received,
            "chenh_lech": diff,
            "loai_sai_lech": kind,
            "gia_tri_chenh_lech": f"{gap_val:,.2f} USD" if r["currency"] == "USD" else money(gap_val),
        })

    return {
        "ky": f"{start} → {end}",
        "so_dong_sai_lech": len(discrepancies),
        "tong_gia_tri_chenh_lech_vnd": money(total_gap_vnd),
        "dong": discrepancies,
        "ghi_chu": "Đối chiếu số lượng đặt trên PO với số lượng đã nhập kho (GRN). Kho phân tích hiện chưa lưu hóa đơn VAT đầu vào nên đối soát tập trung 2 chiều PO ↔ GRN.",
    }
