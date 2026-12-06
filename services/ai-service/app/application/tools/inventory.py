"""Phân hệ Kho vận & Quản trị tồn kho: tình trạng tồn, thẻ kho, hàng tồn chậm luân chuyển."""
from __future__ import annotations

from datetime import date, timedelta

from ...domain.models import Actor
from ...infrastructure import db as database
from .common import as_of, db, money, pct, period, stock_rows, ua, unaccent

def inventory_status(actor: Actor, args: dict) -> dict:
    con = db()
    rows, today = stock_rows(con, args)
    mode = args.get("mode", "low_stock")
    limit = min(int(args.get("limit") or 15), 30)
    stale = (today - timedelta(days=60)).isoformat()
    pick = {
        "out_of_stock": lambda r: r["available"] <= 0 and r["q90"] > 0,
        "low_stock": lambda r: r["rate"] > 0 and r["available"] > 0 and (r["available"] + r["incoming"]) / r["rate"] < 15,
        "overstock": lambda r: r["on_hand"] > 0 and (r["cover"] is None or r["cover"] > 90),
        "slow_moving": lambda r: r["on_hand"] > 0 and (r["last_sale"] is None or r["last_sale"] < stale),
        "all": lambda r: True,
    }[mode]
    chosen = [r for r in rows if pick(r)]
    sort = {"out_of_stock": lambda r: -r["q90"], "low_stock": lambda r: r["cover"] or 0,
            "overstock": lambda r: -(r["on_hand"] * r["cost_price"]),
            "slow_moving": lambda r: -(r["on_hand"] * r["cost_price"]), "all": lambda r: -r["q90"]}[mode]
    chosen.sort(key=sort)
    value = sum(r["on_hand"] * r["cost_price"] for r in rows)
    return {
        "ngay_du_lieu": today.isoformat(), "che_do": mode, "so_ma_thoa_dieu_kien": len(chosen),
        "tong_gia_tri_ton_kho_pham_vi_loc": money(value),
        "gia_tri_ton_cua_nhom_nay": money(sum(r["on_hand"] * r["cost_price"] for r in chosen)),
        "dong": [{"sku": r["sku"], "ten": r["name"], "nganh": r["category"], "ton_thuc_te": r["on_hand"],
                  "kha_dung": r["available"], "ban_30_ngay": int(r["q30"]), "ban_90_ngay": int(r["q90"]),
                  "so_ngay_du_ban": round(r["cover"]) if r["cover"] is not None else "không bán 90 ngày",
                  "dang_ve": r["incoming"], "du_kien_ve": r["next_arrival"], "ban_gan_nhat": r["last_sale"],
                  "gia_tri_ton": money(r["on_hand"] * r["cost_price"]), "ncc": r["supplier"]}
                 for r in chosen[:limit]],
        "ghi_chu": "Số ngày đủ bán = khả dụng / bình quân bán 90 ngày.",
    }

# Nhãn tiếng Việt cho loại chứng từ trên sổ cái tồn kho; loại chưa biết giữ nguyên mã
DOC_TYPE_LABELS = {
    "PURCHASE_RECEIPT": "Nhập kho mua hàng", "GOODS_RECEIPT": "Nhập kho mua hàng",
    "DELIVERY_NOTE": "Xuất kho bán hàng", "SALES_INVOICE": "Xuất kho bán hàng", "SALES_ORDER": "Xuất kho bán hàng",
    "SALES_RETURN_RECEIPT": "Nhận hàng trả lại", "SALES_RETURN_TRANSFER_IN": "Chuyển hàng trả về kho",
    "SALES_RETURN_TRANSFER_OUT": "Chuyển hàng trả khỏi kho", "PURCHASE_RETURN": "Xuất trả nhà cung cấp",
}


def _exact_product(con: database.Connection, sku: str | None) -> dict:
    """Tìm sản phẩm theo đúng Internal Code đầy đủ (truy vết chứng từ). Không khớp thì trả gợi ý, không tự đoán."""
    code = (sku or "").strip()
    if not code:
        return {"loi": "Cần Internal Code đầy đủ của sản phẩm"}
    row = con.execute("select id, sku, name, cost_price from dim_product where lower(sku) = lower(?)", [code]).fetchone()
    if row:
        return dict(zip(row.keys(), row))
    hints = con.execute(f"select sku, name from dim_product where {ua('sku')} like ? order by sku limit 5",
                        [f"%{unaccent(code)}%"]).fetchall()
    return {"loi": f"Không có sản phẩm mã '{code}'. Hãy dùng đúng Internal Code đầy đủ.",
            "goi_y": [{"sku": h["sku"], "ten": h["name"]} for h in hints]}


def stock_card_trace(actor: Actor, args: dict) -> dict:
    """Thẻ kho của một Internal Code: tồn đầu kỳ, tổng nhập/xuất, tồn cuối kỳ và các phát sinh gần nhất theo chứng từ."""
    con = db()
    product = _exact_product(con, args.get("sku"))
    if "loi" in product:
        return product
    start, end = period(con, args.get("start_date"), args.get("end_date"), default_days=30)
    where, params = "m.product_id = ?", [product["id"]]
    if args.get("warehouse_id"):
        where, params = where + " and m.warehouse_id = ?", [*params, int(args["warehouse_id"])]

    opening = con.execute(f"select coalesce(sum(m.delta), 0) from stock_move m where {where} and m.date < ?",
                          [*params, start]).fetchone()[0]
    received, issued, count = con.execute(f"""select coalesce(sum(case when m.delta > 0 then m.delta end), 0),
            coalesce(sum(case when m.delta < 0 then -m.delta end), 0), count(*)
            from stock_move m where {where} and m.date between ? and ?""", [*params, start, end]).fetchone()
    limit = min(int(args.get("limit") or 20), 50)
    rows = con.execute(f"""select m.date, m.doc_type, m.doc_id, m.delta, m.warehouse_id, m.balance_after, s.name staff
            from stock_move m left join dim_staff s on s.id = m.created_by
            where {where} and m.date between ? and ? order by m.date desc, m.move_id desc limit ?""",
                       [*params, start, end, limit]).fetchall()
    return {
        "sku": product["sku"], "ten": product["name"], "ky": f"{start} → {end}",
        "kho": int(args["warehouse_id"]) if args.get("warehouse_id") else "tất cả kho",
        "ton_dau_ky": int(opening), "nhap_trong_ky": int(received), "xuat_trong_ky": int(issued),
        "ton_cuoi_ky": int(opening + received - issued), "so_phat_sinh": int(count),
        "dong": [{"ngay": r["date"], "loai": DOC_TYPE_LABELS.get(r["doc_type"], r["doc_type"]), "so_chung_tu": r["doc_id"],
                  "nhap": int(r["delta"]) if r["delta"] > 0 else 0, "xuat": -int(r["delta"]) if r["delta"] < 0 else 0,
                  "ton_sau_tai_kho": r["balance_after"], "kho_id": r["warehouse_id"],
                  "nguoi_thuc_hien": r["staff"] or "hệ thống"} for r in rows],
        "ghi_chu": f"Hiển thị {len(rows)}/{count} phát sinh gần nhất trong kỳ, mới nhất trước. "
                   "Tồn sau tại kho là số dư của đúng kho phát sinh chứng từ.",
    }

# Nhóm tuổi tồn (số ngày không bán) và kịch bản xả hàng tương ứng
DEADSTOCK_BUCKETS = [
    (365, "Trên 365 ngày", "Thanh lý hoặc thương lượng trả nhà cung cấp; chấp nhận bán dưới giá vốn để thu hồi tiền."),
    (180, "181 - 365 ngày", "Xả về quanh giá vốn, chào khách dự án hoặc đại lý lớn theo lô."),
    (0, "90 - 180 ngày", "Khuyến mãi 5 - 10% hoặc bán kèm với mã bán chạy cùng ngành hàng."),
]


def slow_moving_deadstock_radar(actor: Actor, args: dict) -> dict:
    """Hàng tồn lâu không bán: tuổi tồn, vốn ứ đọng, chi phí giữ hàng ước tính và kịch bản xả hàng."""
    con = db()
    rows, today = stock_rows(con, args)
    min_idle = max(int(args.get("min_idle_days") or 90), 30)
    holding_rate = float(args.get("annual_holding_rate_percent") or 20) / 100
    limit = min(int(args.get("limit") or 15), 30)
    # Mã chưa từng bán: tuổi tồn tính từ lần nhập kho đầu tiên
    first_in = dict(con.execute("select product_id, min(date) from stock_move where delta > 0 group by product_id").fetchall())

    items = []
    for r in rows:
        since = r["last_sale"] or first_in.get(r["id"])
        if r["on_hand"] <= 0 or not since:
            continue
        idle = (today - date.fromisoformat(since)).days
        if idle < min_idle:
            continue
        capital = r["on_hand"] * (r["cost_price"] or 0)
        _, label, action = next(b for b in DEADSTOCK_BUCKETS if idle > b[0])
        items.append((capital, idle, label, action, r))
    items.sort(key=lambda i: i[0], reverse=True)

    buckets = {label: {"so_ma": 0, "von_ua_dong": 0.0} for _, label, _ in DEADSTOCK_BUCKETS}
    for capital, _, label, _, _ in items:
        buckets[label]["so_ma"] += 1
        buckets[label]["von_ua_dong"] += capital
    total_capital = sum(i[0] for i in items)
    holding = sum(capital * holding_rate * idle / 365 for capital, idle, *_ in items)
    stock_value = sum(r["on_hand"] * (r["cost_price"] or 0) for r in rows)

    return {
        "ngay_du_lieu": today.isoformat(),
        "dieu_kien": f"Còn tồn và không bán từ {min_idle} ngày trở lên",
        "so_ma_ton_cham": len(items),
        "von_ua_dong": money(total_capital),
        "ty_trong_tren_tong_ton": pct(total_capital, stock_value),
        "chi_phi_giu_hang_uoc_tinh": money(holding),
        "theo_tuoi_ton": [{"nhom": label, "so_ma": b["so_ma"], "von_ua_dong": money(b["von_ua_dong"])}
                          for label, b in buckets.items() if b["so_ma"]],
        "dong": [{
            "sku": r["sku"], "ten": r["name"], "nganh": r["category"], "hang": r["brand"],
            "ton_thuc_te": int(r["on_hand"]), "so_ngay_khong_ban": idle,
            "ban_gan_nhat": r["last_sale"] or "Chưa từng bán", "nhom_tuoi_ton": label,
            "von_ua_dong": money(capital), "gia_von": money(r["cost_price"] or 0),
            "chi_phi_giu_hang_uoc_tinh": money(capital * holding_rate * idle / 365),
            "kich_ban_xa_hang": action,
            **({"canh_bao": f"Vẫn còn {int(r['incoming'])} đang về từ PO mở: cân nhắc giảm hoặc hủy PO."}
               if r["incoming"] > 0 else {}),
        } for capital, idle, label, action, r in items[:limit]],
        "ghi_chu": f"Hiển thị {min(limit, len(items))}/{len(items)} mã, xếp theo vốn ứ đọng. Tuổi tồn tính từ lần bán "
                   "gần nhất; mã chưa từng bán tính từ lần nhập kho đầu tiên. Chi phí giữ hàng là ước tính với giả định "
                   f"{holding_rate * 100:g}%/năm trên giá vốn (vốn, kho bãi, hao mòn), không phải số liệu kế toán.",
    }


def inter_warehouse_transfer_plan(actor: Actor, args: dict) -> dict:
    """Phân tích tồn kho từng kho (`stock_by_warehouse`) để đề xuất điều chuyển hàng từ kho dư sang kho thiếu cục bộ."""
    con = db()
    today = as_of(con).isoformat()
    limit = min(int(args.get("limit") or 10), 25)
    try:
        rows = con.execute("""
            select w.warehouse_id, w.product_id, w.on_hand, w.available,
                   p.sku, p.name, p.category, p.unit, coalesce(p.min_stock, 5) min_stock, coalesce(p.cost_price, 0) cost_price
            from stock_by_warehouse w
            join dim_product p on p.id = w.product_id
            order by w.product_id, w.warehouse_id
        """).fetchall()
    except Exception:
        return {
            "ngay_du_lieu": today,
            "so_de_xuat": 0,
            "dong": [],
            "ghi_chu": "Kho phân tích chưa có bảng tồn chi tiết theo từng kho (stock_by_warehouse). Hãy chạy POST /api/v1/ai/sync để cập nhật.",
        }

    by_product: dict[int, list[dict]] = {}
    for r in rows:
        by_product.setdefault(r["product_id"], []).append(dict(r))

    proposals = []
    for pid, wh_list in by_product.items():
        if len(wh_list) < 2:
            continue
        min_stock = max(int(wh_list[0]["min_stock"] or 5), 1)
        donors = sorted([w for w in wh_list if int(w["available"]) > min_stock * 2], key=lambda w: -int(w["available"]))
        receivers = sorted([w for w in wh_list if int(w["available"]) < min_stock], key=lambda w: int(w["available"]))
        if not donors or not receivers:
            continue
        donor, receiver = donors[0], receivers[0]
        surplus = int(donor["available"]) - min_stock * 2
        deficit = min_stock - int(receiver["available"])
        transfer_qty = min(surplus, deficit)
        if transfer_qty <= 0:
            continue
        proposals.append({
            "product_id": pid,
            "sku": donor["sku"],
            "ten_sp": donor["name"],
            "nganh": donor["category"],
            "don_vi": donor["unit"] or "Bộ",
            "kho_nguon_id": int(donor["warehouse_id"]),
            "ton_kha_dung_kho_nguon": int(donor["available"]),
            "kho_dich_id": int(receiver["warehouse_id"]),
            "ton_kha_dung_kho_dich": int(receiver["available"]),
            "ton_toi_thieu": min_stock,
            "so_luong_de_xuat_chuyen": transfer_qty,
            "gia_tri_dieu_chuyen": money(transfer_qty * float(donor["cost_price"] or 0)),
        })

    proposals.sort(key=lambda item: -item["so_luong_de_xuat_chuyen"])
    shown = proposals[:limit]
    result = {
        "ngay_du_lieu": today,
        "so_de_xuat": len(proposals),
        "dong": shown,
        "ghi_chu": "Đề xuất chuyển từ kho có tồn khả dụng > 2× định mức tối thiểu sang kho dưới định mức tối thiểu.",
    }
    if shown:
        result["action_schema"] = {
            "action_type": "ACTION_CARD_TRANSFER",
            "action_title": "Đề xuất điều chuyển hàng liên kho",
            "can_execute": actor.can("inventory.create"),
            "required_permission": "inventory.create",
            "as_of": today,
            "items": shown,
        }
    return result


def warehouse_slotting_rebalance(actor: Actor, args: dict) -> dict:
    """Phân loại ABC theo sản lượng xuất bán 90 ngày để khuyến nghị vị trí sắp xếp kho (Golden Zone cho Nhóm A)."""
    con = db()
    today = as_of(con)
    d90 = (today - timedelta(days=89)).isoformat()
    limit = min(int(args.get("limit") or 15), 30)

    rows = con.execute("""
        select p.sku, p.name, p.category, coalesce(k.on_hand, 0) on_hand,
               coalesce(sum(s.quantity), 0) qty_90d,
               count(distinct s.order_id) pick_frequency
        from dim_product p
        left join stock k on k.product_id = p.id
        left join fact_sales s on s.product_id = p.id and s.date >= ?
        group by p.id
        having qty_90d > 0
        order by pick_frequency desc, qty_90d desc
    """, [d90]).fetchall()

    total_picks = sum(int(r["pick_frequency"] or 0) for r in rows) or 1
    cumulative = 0
    counts = {"A": 0, "B": 0, "C": 0}
    classified = []
    for r in rows:
        picks = int(r["pick_frequency"] or 0)
        cumulative += picks
        share = cumulative / total_picks * 100.0
        if share <= 80.0:
            abc, zone = "A", "Khu Vàng (gần cửa xuất, tầng thấp)"
        elif share <= 95.0:
            abc, zone = "B", "Khu Trung tâm (lối đi chính)"
        else:
            abc, zone = "C", "Khu Dự trữ sâu / tầng cao"
        counts[abc] += 1
        classified.append({
            "nhom_abc": abc,
            "sku": r["sku"],
            "ten": r["name"],
            "nganh": r["category"],
            "so_lan_xuat_90_ngay": picks,
            "san_luong_90_ngay": int(r["qty_90d"] or 0),
            "ton_hien_tai": int(r["on_hand"] or 0),
            "vi_tri_khuyen_nghi": zone,
        })

    group_filter = (args.get("abc_group") or "all").upper()
    if group_filter in ("A", "B", "C"):
        classified = [c for c in classified if c["nhom_abc"] == group_filter]

    return {
        "ngay_du_lieu": today.isoformat(),
        "phan_bo_abc": counts,
        "dong": classified[:limit],
        "ghi_chu": "Phân loại ABC theo tần suất soạn đơn (pick frequency) 90 ngày gần nhất: A = 80% lượt xuất, B = 15% kế tiếp, C = 5% còn lại.",
    }


def cycle_count_dispatcher(actor: Actor, args: dict) -> dict:
    """Phát hiện mã hàng có rủi ro sai lệch tồn (lệch sổ cái vs tồn thực tế, biến động xuất nhập cao) để khởi tạo lệnh kiểm kê đột xuất."""
    con = db()
    today = as_of(con)
    d30 = (today - timedelta(days=29)).isoformat()
    limit = min(int(args.get("limit") or 10), 25)

    rows = con.execute("""
        select p.id, p.sku, p.name, p.category, coalesce(k.on_hand, 0) on_hand,
               coalesce((select sum(m.delta) from stock_move m where m.product_id = p.id), 0) ledger_sum,
               coalesce((select count(*) from stock_move m where m.product_id = p.id and m.date >= ?), 0) moves_30d
        from dim_product p
        left join stock k on k.product_id = p.id
    """, [d30]).fetchall()

    suspects = []
    for r in rows:
        on_hand = int(r["on_hand"] or 0)
        ledger = int(r["ledger_sum"] or 0)
        diff = on_hand - ledger
        moves = int(r["moves_30d"] or 0)
        if diff != 0:
            priority, reason = 0, f"Lệch số dư tồn ({on_hand}) so với sổ cái thẻ kho ({ledger}), chênh {diff:+d}"
        elif moves >= 15:
            priority, reason = 1, f"Tần suất biến động kho rất cao ({moves} chứng từ/30 ngày)"
        else:
            continue
        suspects.append((priority, -abs(diff), -moves, {
            "product_id": r["id"],
            "sku": r["sku"],
            "ten_sp": r["name"],
            "nganh": r["category"],
            "ton_hien_tai": on_hand,
            "tong_so_cai_the_kho": ledger,
            "chenh_lech": diff,
            "so_phat_sinh_30_ngay": moves,
            "uu_tien": "Khẩn cấp (Lệch sổ)" if priority == 0 else "Định kỳ (Biến động cao)",
            "ly_do_kiem_ke": reason,
        }))

    suspects.sort(key=lambda x: (x[0], x[1], x[2]))
    shown = [item for *_, item in suspects[:limit]]
    return {
        "ngay_du_lieu": today.isoformat(),
        "so_ma_can_kiem_ke": len(suspects),
        "quyen_tao_lenh_kiem_ke": actor.can("inventory.create"),
        "dong": shown,
        "ghi_chu": "Ưu tiên kiểm kê các mã có chênh lệch giữa bảng tồn và tổng thẻ kho, kế tiếp là mã có tần suất xuất nhập lớn trong 30 ngày.",
    }
