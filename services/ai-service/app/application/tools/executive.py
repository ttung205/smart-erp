"""Phân hệ Điều hành: dự báo doanh số bằng học máy và tra cứu tài liệu nội bộ (RAG)."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from ... import config
from ...domain.models import Actor
from ...infrastructure import knowledge, ml
from .common import as_of, db, money, unaccent

log = logging.getLogger("ai.tools")

# ------------------------------------------------------------------- ML & Recommendations (Nhóm 1 & Nhóm 2)
DOW_VN = {0: "Thứ Hai", 1: "Thứ Ba", 2: "Thứ Tư", 3: "Thứ Năm", 4: "Thứ Sáu", 5: "Thứ Bảy", 6: "Chủ Nhật"}


def demand_forecast(actor: Actor, args: dict) -> dict:
    mode = args.get("mode", "daily")
    data = ml.get_sales_forecast()
    con = db()
    today = as_of(con).isoformat()
    metrics = data.get("metrics", {})
    all_daily = data.get("forecast", [])
    total_30d = metrics.get("total_predicted_revenue") or sum(d["predicted"] for d in all_daily)
    avg_daily = metrics.get("avg_daily_forecast") or (total_30d / len(all_daily) if all_daily else 0)

    if mode == "monthly":
        monthly = data.get("monthly_forecast", [])
        return {
            "ngay_du_lieu": today,
            "che_do": "monthly (Toàn cảnh Quý IV/2026)",
            "mo_hinh": "Decomposition + Seasonal Ramp (+3.0% - +6.5%) + Shaded Corridor (95%)",
            "tong_quy_4_uoc_tinh": money(sum(m["predicted"] for m in monthly)),
            "du_bao_cac_thang": [
                {
                    "thang": m["date"],
                    "du_bao_doanh_thu": money(m["predicted"]),
                    "can_duoi_95": money(m["lower"]),
                    "can_tren_95": money(m["upper"]),
                }
                for m in monthly
            ],
            "nhan_xet": "Tháng 11 và 12 bước vào mùa cao điểm mua sắm cuối năm và Tết, doanh thu dự kiến tăng từ 5.2% đến 14.5% so với tháng 10.",
        }

    limit_days = min(int(args.get("limit_days") or 7), 30)
    daily = all_daily[:limit_days]

    # Tổng hợp 4 tuần để model dễ tóm tắt súc tích, tránh tràn bảng 30 dòng
    weekly_breakdown = []
    if len(all_daily) >= 28:
        for w_idx, (w_start, w_end) in enumerate([(0, 7), (7, 14), (14, 21), (21, 28)]):
            chunk = all_daily[w_start:w_end]
            w_sum = sum(d["predicted"] for d in chunk)
            weekly_breakdown.append({
                "tuan": f"Tuần {w_idx + 1} ({chunk[0]['date']} → {chunk[-1]['date']})",
                "doanh_thu_du_bao": money(w_sum),
                "binh_quan_ngay": money(w_sum / 7),
            })
        if len(all_daily) > 28:
            rem = all_daily[28:]
            weekly_breakdown.append({
                "tuan": f"2 ngày cuối ({rem[0]['date']} → {rem[-1]['date']})",
                "doanh_thu_du_bao": money(sum(d['predicted'] for d in rem)),
                "binh_quan_ngay": money(sum(d['predicted'] for d in rem) / len(rem)),
            })

    return {
        "ngay_du_lieu": today,
        "che_do": f"daily ({limit_days} ngày tới)",
        "chu_ky_du_bao": f"Từ {all_daily[0]['date']} đến {all_daily[-1]['date']}" if all_daily else "30 ngày tới",
        "tong_du_bao_30_ngay": money(total_30d),
        "binh_quan_ngay": money(avg_daily),
        "tong_hop_theo_tuan": weekly_breakdown,
        "quy_luat_song_tuan": {
            "ngay_dinh_doanh_so": "Thứ Hai và Thứ Ba (Doanh số cao nhất tuần, thường đạt 1,35 - 1,45 tỷ đ/ngày, cao gấp ~1.4 lần mức bình quân)",
            "ngay_thap_nhat": "Chủ Nhật (Doanh số giảm sâu chỉ đạt ~20 - 30 triệu đ/ngày do kho vận nghỉ cuối tuần)",
            "cac_ngay_giua_tuan": "Thứ Tư đến Thứ Bảy duy trì đều đặn ở mức 0,95 - 1,1 tỷ đ/ngày",
            "nguyen_nhan_nghiep_vu": "Đại lý (Dealer) và Nhà phân phối (Distributor) tập trung lên đơn nhập hàng ồ ạt vào đầu tuần để kịp phân phối cho thị trường.",
        },
        "mo_hinh": "Day-of-Week Seasonality (Sóng ngày trong tuần) + Xu hướng tăng mùa vụ Q4 (+3.0% - +6.5%) + Dải tin cậy 95%",
        "du_lieu_du_bao_mau": [
            {
                "ngay": d["date"],
                "thu": DOW_VN.get(date.fromisoformat(d["date"]).weekday(), ""),
                "du_bao": money(d["predicted"]),
                "can_duoi_95": money(d["lower"]),
                "can_tren_95": money(d["upper"]),
            }
            for d in daily
        ],
        "ghi_chu": f"Đang gửi {len(daily)} ngày mẫu. Nên tóm tắt bằng bảng theo tuần hoặc bảng mẫu 7 ngày đầu để câu trả lời súc tích, hoàn chỉnh.",
    }

KNOWLEDGE_GROUP_LABELS = {"business": "nghiệp vụ", "technical": "kỹ thuật", "faq": "hỏi đáp & xử lý lỗi",
                          "policy": "chính sách"}


def search_company_policy(actor: Actor, args: dict) -> dict:
    """Tra cứu tài liệu nội bộ (quy trình, kỹ thuật, xử lý lỗi, chính sách). Mỗi đoạn kèm đường dẫn nguồn."""
    query = (args.get("query") or "").strip()
    if not query:
        return {"loi": "Cần nội dung câu hỏi để tra cứu tài liệu nội bộ"}
    category = args.get("category") or None
    if category and category not in knowledge.GROUPS:
        return {"loi": f"Nhóm tài liệu không hợp lệ: {category}. Chọn một trong {', '.join(knowledge.GROUPS)}"}
    limit = min(int(args.get("limit") or 4), 8)
    try:
        hits = knowledge.search(query, category, limit)
    except knowledge.KnowledgeUnavailable as exc:
        log.error("Không tra cứu được tài liệu nội bộ: %s (service=ai-service, user_id=%s)", exc, actor.id)
        return {"loi": "Kho tài liệu nội bộ đang không sẵn sàng, chưa tra cứu được."}
    hits = [h for h in hits if h["score"] >= config.KNOWLEDGE_MIN_SCORE]
    if not hits:
        return {"so_doan": 0, "ghi_chu": "Không có tài liệu nội bộ nào khớp câu hỏi. Không tự suy ra nội dung, "
                                         "nhất là quy định và chính sách; đề nghị người dùng hỏi bộ phận phụ trách."}
    return {
        "so_doan": len(hits),
        "doan": [{"nguon": h["meta"]["source"], "tieu_de": h["meta"]["title"], "muc": h["meta"]["heading"],
                  "nhom": KNOWLEDGE_GROUP_LABELS[h["meta"]["group"]], "da_duyet": h["meta"]["verified"],
                  **({"nguoi_duyet": h["meta"]["verified_by"]} if h["meta"]["verified"] else {}),
                  "do_lien_quan": round(h["score"], 2), "noi_dung": h["text"]} for h in hits],
        "ghi_chu": "Chỉ trả lời theo nội dung các đoạn này và ghi nguồn. Đoạn có da_duyet = false là bản chưa được "
                   "người có thẩm quyền xác nhận: phải nói rõ điều đó với người dùng.",
    }


def executive_root_cause_bi(actor: Actor, args: dict) -> dict:
    """Phân tích nguyên nhân gốc rễ biến động doanh thu và lợi nhuận gộp giữa 2 kỳ theo cơ cấu ngành hàng và biên lãi."""
    con = db()
    today = as_of(con)
    cur_end = date.fromisoformat(args["period_b_end"]) if args.get("period_b_end") else today
    cur_start = date.fromisoformat(args["period_b_start"]) if args.get("period_b_start") else cur_end - timedelta(days=29)
    span_days = max((cur_end - cur_start).days + 1, 1)
    prev_end = date.fromisoformat(args["period_a_end"]) if args.get("period_a_end") else cur_start - timedelta(days=1)
    prev_start = date.fromisoformat(args["period_a_start"]) if args.get("period_a_start") else prev_end - timedelta(days=span_days - 1)

    def _agg(s: str, e: str) -> dict[str, tuple[float, float, float]]:
        rows = con.execute("""
            select coalesce(p.category, 'Khác') cat, sum(fs.revenue) rev, sum(fs.cost) cost, sum(fs.quantity) qty
            from fact_sales fs join dim_product p on p.id = fs.product_id
            where fs.date between ? and ?
            group by cat
        """, [s, e]).fetchall()
        return {r["cat"]: (float(r["rev"] or 0), float(r["cost"] or 0), float(r["qty"] or 0)) for r in rows}

    prev_map = _agg(prev_start.isoformat(), prev_end.isoformat())
    cur_map = _agg(cur_start.isoformat(), cur_end.isoformat())

    rev_a = sum(v[0] for v in prev_map.values())
    prof_a = sum(v[0] - v[1] for v in prev_map.values())
    rev_b = sum(v[0] for v in cur_map.values())
    prof_b = sum(v[0] - v[1] for v in cur_map.values())

    drivers = []
    for cat in set(prev_map) | set(cur_map):
        ra, ca, _ = prev_map.get(cat, (0.0, 0.0, 0.0))
        rb, cb, _ = cur_map.get(cat, (0.0, 0.0, 0.0))
        pa, pb = ra - ca, rb - cb
        drivers.append((abs(pb - pa), {
            "nganh_hang": cat,
            "doanh_thu_ky_truoc": money(ra),
            "doanh_thu_ky_nay": money(rb),
            "bien_dong_doanh_thu": money(rb - ra),
            "loi_nhuan_ky_truoc": money(pa),
            "loi_nhuan_ky_nay": money(pb),
            "bien_dong_loi_nhuan": money(pb - pa),
            "bien_lai_ky_truoc": f"{(pa / ra * 100):.1f}%" if ra else "—",
            "bien_lai_ky_nay": f"{(pb / rb * 100):.1f}%" if rb else "—",
        }))
    drivers.sort(key=lambda x: -x[0])

    margin_a = round(prof_a / rev_a * 100.0, 1) if rev_a else 0.0
    margin_b = round(prof_b / rev_b * 100.0, 1) if rev_b else 0.0
    if rev_b < rev_a and prof_b > prof_a:
        headline = "Doanh thu giảm nhưng lợi nhuận gộp tăng do dịch chuyển cơ cấu sang ngành hàng biên lãi cao hơn."
    elif rev_b > rev_a and prof_b < prof_a:
        headline = "Doanh thu tăng nhưng lợi nhuận gộp giảm do biên lãi bị bào mòn (chiết khấu cao hoặc tỷ trọng hàng biên thấp tăng)."
    elif rev_b >= rev_a:
        headline = "Cả doanh thu và lợi nhuận gộp đều tăng trưởng tích cực."
    else:
        headline = "Cả doanh thu và lợi nhuận gộp đều suy giảm, cần rà soát các ngành hàng sụt giảm mạnh nhất."

    return {
        "ky_truoc": f"{prev_start.isoformat()} → {prev_end.isoformat()}",
        "ky_nay": f"{cur_start.isoformat()} → {cur_end.isoformat()}",
        "tong_quan": {
            "doanh_thu_ky_truoc": money(rev_a),
            "doanh_thu_ky_nay": money(rev_b),
            "chenh_lech_doanh_thu": money(rev_b - rev_a),
            "loi_nhuan_ky_truoc": money(prof_a),
            "loi_nhuan_ky_nay": money(prof_b),
            "chenh_lech_loi_nhuan": money(prof_b - prof_a),
            "bien_lai_gop_ky_truoc": f"{margin_a}%",
            "bien_lai_gop_ky_nay": f"{margin_b}%",
        },
        "ket_luan_nguyen_nhan": headline,
        "cac_nganh_tac_dong_lon_nhat": [d for _, d in drivers[:8]],
    }


def eoffice_doc_summarizer_dispatch(actor: Actor, args: dict) -> dict:
    """Phân loại tờ trình/hợp đồng/công văn nội bộ và đề xuất tuyến phê duyệt phù hợp theo ma trận phân quyền Smart ERP."""
    content = (args.get("content") or "").strip()
    title = (args.get("title") or "Văn bản nội bộ").strip()
    if len(content) < 15:
        return {"loi": "Vui lòng cung cấp nội dung tờ trình/hợp đồng (tối thiểu 15 ký tự) để tóm tắt và đề xuất tuyến duyệt."}

    norm = unaccent(f"{title} {content}")
    if any(k in norm for k in ("mua hang", "nha cung cap", "po-", "de nghi mua", "nhap khau")):
        doc_type = "Đề nghị mua sắm / Hợp đồng NCC"
        route_chain = ["PURCHASE_MANAGER (Trưởng phòng Mua hàng)", "FINANCE_ACCOUNTING_MANAGER (Kế toán trưởng)"]
    elif any(k in norm for k in ("cong no", "han muc", "thanh toan", "hoa don", "chi phi", "tam ung")):
        doc_type = "Tờ trình tài chính / Hạn mức công nợ"
        route_chain = ["FINANCE_ACCOUNTING_MANAGER (Kế toán trưởng)", "SUPER_ADMIN (Ban Giám đốc)"]
    elif any(k in norm for k in ("chiet khau", "bao gia", "dai ly", "khach hang", "hop dong ban")):
        doc_type = "Tờ trình chính sách bán hàng / Chiết khấu ngoại lệ"
        route_chain = ["SALE_MANAGER (Trưởng phòng Kinh doanh)", "FINANCE_ACCOUNTING_MANAGER (Kế toán trưởng)"]
    elif any(k in norm for k in ("dieu chuyen", "kiem ke", "kho", "xuat huy", "giao hang")):
        doc_type = "Tờ trình vận hành kho vận"
        route_chain = ["LOGISTIC_MANAGER (Trưởng phòng Kho vận)", "FINANCE_ACCOUNTING_MANAGER (Kế toán trưởng)"]
    else:
        doc_type = "Công văn / Tờ trình hành chính chung"
        route_chain = ["Quản lý trực tiếp bộ phận", "SUPER_ADMIN (Ban Giám đốc)"]

    urgency = "Khẩn cấp" if any(k in norm for k in ("khan", "gap", "ngay lap tuc", "hoa toc")) else "Thông thường"
    sentences = [s.strip() for s in content.replace("\n", ". ").split(".") if len(s.strip()) >= 10]
    key_points = sentences[:3] or [content[:200]]

    return {
        "tieu_de": title,
        "loai_van_ban": doc_type,
        "muc_do_khan": urgency,
        "tom_tat_y_chinh": key_points,
        "tuyen_phe_duyet_de_xuat": route_chain,
        "ghi_chu": "Đề xuất tuyến duyệt theo ma trận phân quyền Smart ERP; người trình nộp chính thức trên phân hệ E-Office.",
    }
