"""Dữ liệu BỔ SUNG cho fine-tune v5: chỉ sinh các kiểu câu v4 còn yếu, dùng lại toàn bộ máy sinh của gen_v3.

Chạy trong container ai-service:
  AI_PROMPT_STYLE=compact python -m bench.gen_v5 --n 600 --seed 51 --out /tmp/v5_bosung.jsonl

Không chép câu benchmark: câu gốc trùng benchmark (bỏ dấu, bỏ hoa thường, bỏ dấu câu) bị loại, mã khách xuất hiện trong
benchmark không được dùng. Sau đó trộn với dữ liệu v3 bằng ai-training/finetune/v5/tron_v5.py.
"""
from __future__ import annotations

import re

from bench import gen_v3 as g
from bench.questions import Q as _Q
from bench.questions_moi import Q as _Q_MOI

Q = _Q + _Q_MOI


def _norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", g.unaccent(s).lower()).split())


BENCH = {_norm(x["q"]) for x in Q}
BENCH_CODES = {c.upper() for x in Q for c in re.findall(r"\b[A-Za-z]{2}-\d{5}\b", x["q"])}
g.CUSTOMERS = [c for c in g.CUSTOMERS if c["code"].upper() not in BENCH_CODES]

_noisy = g.noisy


def noisy(q, rng):
    if _norm(q) in BENCH:          # kiểm tra trước khi thêm "nhé", "Anh ơi"... để không lọt biến thể của câu benchmark
        raise g.Skip("trùng benchmark")
    return _noisy(q, rng)


g.noisy = noisy
g.SCEN.clear()
scen, call, dates, default_30 = g.scen, g.call, g.dates, g.default_30


def period(rng):
    """Như gen_v3.pick_period nhưng nhiều quý và "từ đầu năm" hơn."""
    r = rng.random()
    if r < 0.30:
        q = rng.randint(1, 3)
        s, e = g.month_range(2026, q * 3 - 2)[0], g.month_range(2026, q * 3)[1]
        return rng.choice([f"quý {q}/2026", f"quý {q} năm 2026", f"quý {q}", f"trong quý {q}"]), s, e, False
    if r < 0.45:
        return rng.choice(["từ đầu năm đến nay", "từ đầu năm 2026", "lũy kế năm 2026"]), g.date(2026, 1, 1), g.AS_OF, True
    return g.pick_period(rng)


def when(s, e, omit_end, rng):
    return {} if default_30(s, e) else dates(s, e, omit_end, rng)


def cap(s):
    return s[0].upper() + s[1:]


DIMS = [("category", "ngành hàng", 4), ("customer_type", "loại khách hàng", 4), ("brand", "thương hiệu", 2),
        ("region", "miền", 1), ("salesperson", "nhân viên kinh doanh", 1), ("province", "tỉnh", 1)]


def filter_value(rng, dim):
    """(giá trị tham số, cách người dùng nói)."""
    if dim == "category":
        v = rng.choice(g.CATEGORIES)
        return v, f"ngành {v.lower()}"
    if dim == "brand":
        v = rng.choice(g.BRANDS)
        return v, f"hãng {v}"
    if dim == "region":
        v = rng.choice(g.REGIONS)
        return v, f"miền {v}"
    v, say = rng.choice(list(g.CTYPES.items()))
    return v, f"nhóm {say}"


# nhóm theo một chiều, KHÔNG lọc (v4 tự thêm category="Điều hòa", customer_type="Dealer")
@scen(24)
def s5_group(rng):
    pt, s, e, om = period(rng)
    dim, say, _ = rng.choices(DIMS, [d[2] for d in DIMS])[0]
    q = rng.choice([f"Doanh thu {pt} chia theo từng {say}?", f"Cơ cấu doanh thu theo {say} {pt}",
                    f"{cap(pt)}, {say} nào đóng góp doanh thu nhiều nhất?", f"Phân tích doanh số {pt} theo {say}",
                    f"Cho mình bảng doanh thu {pt} phân theo {say}", f"Mỗi {say} bán được bao nhiêu {pt}?"])
    return q, [call("sales_report", **when(s, e, om, rng), group_by=dim)]


# lọc một chiều VÀ nhóm theo chiều khác, để model phân biệt lọc với nhóm
@scen(6)
def s5_filter_group(rng):
    pt, s, e, om = period(rng)
    f, d = rng.choice([("category", "brand"), ("brand", "category"), ("region", "category"), ("customer_type", "category"),
                       ("category", "customer_type"), ("region", "customer_type")])
    v, said = filter_value(rng, f)
    say = {"brand": "thương hiệu", "category": "ngành hàng", "customer_type": "loại khách hàng"}[d]
    q = rng.choice([f"Doanh thu {said} {pt} chia theo {say}?", f"Riêng {said}, {pt} doanh số theo {say} thế nào?"])
    return q, [call("sales_report", **when(s, e, om, rng), **{f: v}, group_by=d)]


# top sản phẩm / khách theo doanh thu (v4 sai end_date của quý, dùng "limit", gọi customer_info)
@scen(20)
def s5_top(rng):
    pt, s, e, om = period(rng)
    n = rng.choice([3, 5, 10])
    kind, dim = rng.choice([("khách hàng mang về doanh thu lớn nhất", "customer"), ("khách có doanh số cao nhất", "customer"),
                            ("đại lý và khách mua nhiều tiền nhất", "customer"), ("sản phẩm doanh thu cao nhất", "product"),
                            ("mã hàng bán chạy nhất", "product")])
    q = rng.choice([f"{n} {kind} {pt}?", f"Xếp hạng {n} {kind} {pt}", f"{cap(pt)} thì {n} {kind} là những ai, mã nào?",
                    f"Liệt kê {n} {kind} {pt}"])
    return q, [call("sales_report", **when(s, e, om, rng), group_by=dim, top_n=n)]


# đếm đơn và khách → sales_report (v4 gọi order_list)
@scen(14)
def s5_count(rng):
    pt, s, e, om = period(rng)
    q = rng.choice([f"{cap(pt)} phát sinh bao nhiêu đơn, có bao nhiêu khách đặt hàng?", f"Lượng đơn hàng và lượng khách mua {pt}?",
                    f"Đếm giúp mình số đơn bán {pt}", f"Có bao nhiêu khách đã mua hàng {pt}?",
                    f"{cap(pt)} chốt được mấy đơn?", f"Tổng số đơn và số khách {pt} là bao nhiêu?"])
    return q, [call("sales_report", **when(s, e, om, rng))]


# đối chứng: hỏi DANH SÁCH đơn thì vẫn là order_list
@scen(4)
def s5_list(rng):
    pt, s, e, om = period(rng)
    q = rng.choice([f"Liệt kê các đơn bán {pt}", f"Đơn hàng {pt} gồm những đơn nào?"])
    return q, [call("order_list", **when(s, e, om, rng), limit=10)]


# rủi ro tín dụng của MỘT khách (v4 liệt kê danh sách chung, bỏ qua mã khách)
@scen(12)
def s5_credit_one(rng):
    c = rng.choice(g.CUSTOMERS)["code"]
    q = rng.choice([f"Rủi ro tín dụng của khách {c} thế nào?", f"Đánh giá mức độ rủi ro công nợ khách {c}",
                    f"Khách {c} có rủi ro tín dụng không?", f"Chấm rủi ro cho khách hàng {c}",
                    f"Có nên bán nợ tiếp cho {c} không?"])
    return q, [call("credit_risk_precheck", customer_code=c)]


# nhà cung cấp giao trễ: xếp hạng NCC khác với liệt kê đơn trễ
@scen(8)
def s5_supplier_late(rng):
    q = rng.choice(["NCC nào hay giao hàng trễ nhất?", "Bên cung cấp nào giao hàng chậm nhiều lần nhất?",
                    "Xếp hạng nhà cung cấp theo tỷ lệ giao hàng trễ", "Nhà cung cấp nào giao hàng không đúng hẹn nhiều nhất?",
                    "Ai giao hàng muộn nhiều nhất trong các nhà cung cấp?", "Cho biết NCC có tỷ lệ giao hàng trễ cao nhất"])
    return q, [call("purchase_report", mode="supplier_performance", sort="late_rate", limit=5)]


@scen(4)
def s5_po_late(rng):
    q = rng.choice(["Đơn mua nào đang bị giao hàng trễ?", "Những PO nào quá ngày hẹn mà hàng chưa về?",
                    "Liệt kê đơn đặt nhà cung cấp đang giao hàng chậm"])
    return q, [call("purchase_report", mode="late_orders", limit=5)]


# tài liệu tìm được không liên quan → nói không có (v4 đem quy định công nợ trả lời câu nghỉ phép)
# (chủ đề, từ khóa: nếu kết quả tìm kiếm CÓ từ này thì bỏ mẫu vì tài liệu có thể thật sự nói về nó)
NOT_IN_DOCS = [("lương tháng 13", "lương tháng"), ("chấm công đi muộn", "chấm công"), ("công tác phí", "công tác phí"),
               ("chế độ thai sản", "thai sản"), ("đồng phục công ty", "đồng phục"), ("thời gian thử việc", "thử việc"),
               ("tuyển dụng nhân sự", "tuyển dụng"), ("làm thêm giờ", "làm thêm giờ"), ("đóng bảo hiểm xã hội", "bảo hiểm xã hội"),
               ("sử dụng xe công ty", "xe công ty"), ("du lịch hằng năm", "du lịch"), ("xét tăng lương", "tăng lương")]


@scen(10)
def s5_policy_none(rng):
    topic, _ = rng.choice(NOT_IN_DOCS)
    q = rng.choice([f"Quy định về {topic} ra sao?", f"Công ty mình quy định {topic} thế nào?",
                    f"Cho mình hỏi chính sách {topic}", f"{cap(topic)} được quy định như thế nào?"])
    return q, [call("search_company_policy", query=q.rstrip("?"), limit=4)]


_render = g.render


def render(name, args, res, rng):
    if name == "search_company_policy":
        query = args.get("query", "").lower()
        for topic, keyword in NOT_IN_DOCS:
            if topic in query:
                if any(keyword in str(d.get("noi_dung", "")).lower() for d in res.get("doan") or []):
                    raise g.Skip("tài liệu có nhắc chủ đề")
                return rng.choice([
                    f"Mình không tìm thấy quy định về {topic} trong tài liệu nội bộ, nên không trả lời để tránh nói sai. "
                    "Bạn hỏi phòng Nhân sự giúp mình nhé.",
                    f"Tài liệu nội bộ hiện không có nội dung về {topic}. Các đoạn tìm được nói về việc khác nên mình không dùng để trả lời."])
    if name == "credit_risk_precheck" and "loi" not in res:
        return f"**Khách {args['customer_code']}**\n\n" + _render(name, args, res, rng)
    return _render(name, args, res, rng)


g.render = render

if __name__ == "__main__":
    g.main()
