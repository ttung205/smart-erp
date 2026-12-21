"""Trích hồ sơ thống kê (profile.json) từ bản dump MariaDB/MySQL của công ty thật.

    python -m simulator.build_profile --dump E:/du-lieu-cong-ty/database-backup-xxx.sql.gz
    python -m simulator.build_profile --dump ... --value-scale 0.37     # che doanh số tuyệt đối

Nguyên tắc riêng tư:
- Chỉ đọc các bảng và cột trong ALLOW. Bảng người dùng, chat, email, OTP, lương... không bao giờ được phân tích.
- Đầu ra chỉ gồm số tổng hợp: không có tên, mã số thuế, mã khách, mã sản phẩm, số chứng từ.
- Nhãn phân loại (nhóm hàng, hãng) chỉ được in khi có ít nhất MIN_GROUP khách khác nhau mua; phần còn lại gộp vào "Khác".
- Trước khi ghi file, `audit()` kiểm tra không có email, dãy số dài, đường dẫn web hay mã sản phẩm lọt vào kết quả.
- `--value-scale` nhân mọi số tiền với một hệ số (không ghi hệ số vào file) để không lộ doanh số thật.

Mặc định file đầu ra nằm cạnh file dump (ngoài repo). Xem lại nội dung rồi mới tự chép vào simulator/data/.
"""
from __future__ import annotations

import argparse
import calendar
import gzip
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean, median

# Bảng và cột được phép đọc. Mọi thứ khác trong dump bị bỏ qua ngay ở mức dòng.
ALLOW: dict[str, list[str]] = {
    "tbl_pms_sales": ["id", "customer_id", "status", "order_date", "currency", "quotation_id"],
    "tbl_pms_sale_items": ["sale_id", "internal_code", "platform", "brand", "unit", "quantity", "selling_price",
                           "gross_price_vnd", "lead_time_days"],
    "tbl_pms_customers": ["id", "customer_type"],
    "tbl_pms_quotations": ["id", "status", "created_at"],
    "tbl_pms_purchases": ["id", "po_date", "supplier_id", "status", "currency", "exchange_rate", "sub_total"],
    "tbl_pms_purchase_items": ["purchase_id", "internal_code", "quantity", "unit_price", "delivery_date",
                               "receiving_date"],
    "tbl_pms_accounting_debt_entries": ["partner_type", "entry_type", "invoice_date", "due_date"],
}
MIN_GROUP = 5                      # số khách tối thiểu để được in một nhãn phân loại
PROBS = (1, 5, 10, 25, 50, 75, 90, 95, 99)
BAD_STATUS = ("cancel", "reject", "draft")
UNKNOWN_LABELS = {"", "?", "-", "n/a", "na", "null", "none"}

_CREATE = re.compile(r"CREATE TABLE `(\w+)`")
_INSERT = re.compile(r"INSERT INTO `(\w+)` VALUES\s*")
_COLUMN = re.compile(r"\s+`(\w+)`")
_TOKEN = re.compile(r"'((?:[^'\\]|\\.|'')*)'|([^,()'\s][^,()']*)|([(),])", re.S)
_ESC = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "Z": "\x1a"}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.\w+")
_LONG_DIGITS = re.compile(r"\d{7,}")


# ------------------------------------------------------------------ đọc dump
def _unescape(s: str) -> str:
    if "\\" not in s and "''" not in s:
        return s
    return re.sub(r"\\(.)", lambda m: _ESC.get(m[1], m[1]), s.replace("''", "'"), flags=re.S)


def _parse_insert(line: str, start: int, wanted: list[int], ncols: int, table: str) -> list[tuple]:
    rows, row, val = [], None, None
    for m in _TOKEN.finditer(line, start):
        text, bare, punct = m.groups()
        if text is not None:
            val = _unescape(text)
        elif bare is not None:
            bare = bare.strip()
            val = None if bare == "NULL" else bare
        elif punct == "(":
            row = []
        elif row is not None and punct == ",":
            row.append(val)
        elif row is not None and punct == ")":
            row.append(val)
            if len(row) != ncols:
                raise ValueError(f"{table}: dòng dữ liệu có {len(row)} giá trị, cấu trúc bảng có {ncols} cột")
            rows.append(tuple(row[i] for i in wanted))
            row = None
    return rows


def read_dump(path: Path) -> dict[str, list[dict]]:
    """Đọc dòng-theo-dòng; chỉ phân tích các câu INSERT của bảng trong ALLOW."""
    columns: dict[str, list[str]] = {}
    wanted: dict[str, list[int]] = {}
    out: dict[str, list[dict]] = {t: [] for t in ALLOW}
    current = None
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            if current:
                if line.startswith(")"):
                    current = None
                else:
                    m = _COLUMN.match(line)
                    if m:
                        columns[current].append(m[1])
                continue
            m = _CREATE.match(line)
            if m:
                if m[1] in ALLOW:
                    current = m[1]
                    columns[current] = []
                continue
            if not line.startswith("INSERT INTO"):
                continue
            m = _INSERT.match(line)
            if not m or m[1] not in ALLOW:
                continue
            table = m[1]
            if table not in wanted:
                missing = [c for c in ALLOW[table] if c not in columns.get(table, [])]
                if missing:
                    raise ValueError(f"Bảng {table} thiếu cột {missing}; dump khác phiên bản với script")
                wanted[table] = [columns[table].index(c) for c in ALLOW[table]]
            for r in _parse_insert(line, m.end(), wanted[table], len(columns[table]), table):
                out[table].append(dict(zip(ALLOW[table], r)))
    return out


# ------------------------------------------------------------ tiện ích số liệu
def num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def day(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def quantiles(values, scale: float = 1.0, digits: int = 4) -> dict | None:
    v = sorted(values)
    if not v:
        return None
    out = {"n": len(v)}
    for p in PROBS:
        k = (len(v) - 1) * p / 100
        lo = int(k)
        hi = min(lo + 1, len(v) - 1)
        out[f"p{p}"] = round((v[lo] + (v[hi] - v[lo]) * (k - lo)) * scale, digits)
    return out


def concentration(values, cuts=(1, 5, 10, 20, 50)) -> dict:
    v = sorted((x for x in values if x > 0), reverse=True)
    total = sum(v)
    return {f"top{c}pct": round(sum(v[:max(1, math.ceil(len(v) * c / 100))]) / total, 4) for c in cuts} if total else {}


def shares(counter: Counter, digits: int = 4) -> dict:
    total = sum(counter.values())
    return {str(k): round(v / total, digits) for k, v in counter.most_common()} if total else {}


def valid_status(status) -> bool:
    s = (status or "").lower()
    return not any(b in s for b in BAD_STATUS)


def clean_label(x) -> str | None:
    s = (x or "").strip()
    return None if s.lower() in UNKNOWN_LABELS else s


def coarse_group(platform: str | None) -> str:
    p = (platform or "").lower()
    if not clean_label(p):
        return "Chưa phân loại"
    if "grease" in p or "lubric" in p or re.search(r"\boil", p):
        return "Mỡ - dầu bôi trơn"
    if "seal" in p:
        return "Phớt"
    if "bearing" in p or "bushing" in p or "sleeve" in p:
        return "Vòng bi và phụ kiện"
    return "Khác"


def labelled_shares(revenue: Counter, buyers: dict[str, set], top_n: int, min_group: int, labels: set) -> dict:
    """Tỷ trọng doanh thu theo nhãn; nhãn có ít hơn min_group khách mua bị gộp vào 'Khác' (k-ẩn danh)."""
    total = sum(revenue.values())
    out, other = {}, 0.0
    for label, value in revenue.most_common():
        if len(buyers[label]) >= min_group and len(out) < top_n:
            out[label] = round(value / total, 4)
            labels.add(label)
        else:
            other += value
    out["Khác"] = round(other / total, 4)
    return out


# ------------------------------------------------------------- lịch và mùa vụ
def month_series(rows: list[tuple[date, float | None]]) -> list[dict]:
    """[(ngày, giá trị VND hoặc None)] → theo tháng, giá trị chuẩn hóa theo trung bình các tháng đủ dữ liệu."""
    if not rows:
        return []
    lo, hi = min(d for d, _ in rows), max(d for d, _ in rows)
    agg: dict[tuple[int, int], list] = defaultdict(lambda: [0, 0.0])
    for d, v in rows:
        a = agg[(d.year, d.month)]
        a[0] += 1
        a[1] += v or 0.0

    def complete(y: int, m: int) -> bool:
        if (y, m) == (lo.year, lo.month) and lo.day > 3:
            return False
        if (y, m) == (hi.year, hi.month):
            return (date(y, m, calendar.monthrange(y, m)[1]) - hi).days <= 3
        return True

    done = [a[1] for k, a in agg.items() if complete(*k)]
    base = mean(done) if done and mean(done) > 0 else None
    return [{"month": f"{y}-{m:02d}", "n": a[0], "value_index": round(a[1] / base, 4) if base else None,
             "complete": complete(y, m)} for (y, m), a in sorted(agg.items())]


def seasonality(series: list[dict]) -> dict:
    by_year: dict[int, dict[int, float]] = defaultdict(dict)
    for r in series:
        if r["complete"] and r["value_index"] is not None:
            by_year[int(r["month"][:4])][int(r["month"][5:])] = r["value_index"]
    idx: dict[int, list[float]] = defaultdict(list)
    for months in by_year.values():
        if len(months) < 6:
            continue
        ym = mean(months.values())
        for m, v in months.items():
            idx[m].append(v / ym)
    years = sorted(by_year)
    yoy = []
    for a, b in zip(years, years[1:]):
        common = sorted(set(by_year[a]) & set(by_year[b]))
        if common:
            yoy.append({"from": a, "to": b, "months": len(common),
                        "ratio": round(sum(by_year[b][m] for m in common) / sum(by_year[a][m] for m in common), 4)})
    return {"month_of_year": [{"month": m, "index": round(mean(v), 4), "years": len(v)} for m, v in sorted(idx.items())],
            "year_over_year": yoy}


# ------------------------------------------------------------------ dựng hồ sơ
def build_profile(tables: dict[str, list[dict]], value_scale: float = 1.0, min_group: int = MIN_GROUP,
                  purchases_from: date | None = None, include_domain: bool = False) -> tuple[dict, set]:
    """Trả về (profile, tập mã sản phẩm gốc) — tập mã chỉ dùng để audit, không bao giờ ghi ra file."""
    labels: set[str] = set()      # nhãn đã qua k-ẩn danh (chỉ để theo dõi, audit kiểm tra độc lập)
    sales =[s for s in tables["tbl_pms_sales"] if day(s["order_date"]) and valid_status(s["status"])]
    items_by_sale: dict[str, list[dict]] = defaultdict(list)
    for it in tables["tbl_pms_sale_items"]:
        items_by_sale[it["sale_id"]].append(it)
    sales = [s for s in sales if items_by_sale.get(s["id"])]
    all_codes = {c for c in (i["internal_code"] for i in tables["tbl_pms_sale_items"] + tables["tbl_pms_purchase_items"])
                 if c and len(c) >= 4}

    # ---- dòng hàng của các đơn VND
    lines, order_value, order_cust, order_day = [], {}, {}, {}
    for s in sales:
        if (s["currency"] or "VND") != "VND":
            continue
        total = 0.0
        for it in items_by_sale[s["id"]]:
            q, p = num(it["quantity"]), num(it["selling_price"])
            if not q or not p or q <= 0 or p <= 0:
                continue
            gross = num(it["gross_price_vnd"])
            lines.append({"sale": s["id"], "cust": s["customer_id"], "sku": it["internal_code"], "qty": q, "price": p,
                          "rev": q * p, "ratio": p / gross if gross and gross > 0 else None,
                          "lead": num(it["lead_time_days"]), "platform": clean_label(it["platform"]),
                          "brand": clean_label(it["brand"]), "group": coarse_group(it["platform"])})
            total += q * p
        if total > 0:
            order_value[s["id"]] = total
            order_cust[s["id"]] = s["customer_id"]
            order_day[s["id"]] = day(s["order_date"])
    vnd_sales = [s for s in sales if s["id"] in order_value]
    value_med = median(order_value.values())
    total_rev = sum(order_value.values())

    # ---- lịch
    series = month_series([(order_day[s["id"]], order_value[s["id"]]) for s in vnd_sales]
                          + [(day(s["order_date"]), None) for s in sales if s["id"] not in order_value])
    weekday = Counter(day(s["order_date"]).weekday() for s in sales)
    calendar_part = {"monthly": series, **seasonality(series),
                     "weekday_share": {str(k): round(v / sum(weekday.values()), 4) for k, v in sorted(weekday.items())}}

    # ---- đơn hàng
    lines_per_order = Counter(min(len(items_by_sale[s["id"]]), 20) for s in sales)
    status_share = shares(Counter((s["status"] or "?").lower() for s in tables["tbl_pms_sales"]))
    orders_part = {
        "count_valid": len(sales), "status_share": status_share,
        "lines_per_order_share": {("20+" if k == 20 else str(k)): round(v / len(sales), 4) for k, v in sorted(lines_per_order.items())},
        "value_ratio_to_median": quantiles([v / value_med for v in order_value.values()]),
        "value_vnd": quantiles(order_value.values(), value_scale, 0),
        "qty_per_line": quantiles([l["qty"] for l in lines]),
        "selling_to_gross_ratio": quantiles([l["ratio"] for l in lines if l["ratio"]]),
        "lead_time_days": quantiles([l["lead"] for l in lines if l["lead"] is not None and 0 <= l["lead"] <= 365]),
        "non_vnd_share": round(1 - len(vnd_sales) / len(sales), 4),
    }

    # ---- khách hàng
    cust_rev, cust_days = Counter(), defaultdict(set)
    for sid, value in order_value.items():
        cust_rev[order_cust[sid]] += value
        cust_days[order_cust[sid]].add(order_day[sid])
    cust_orders = Counter(order_cust[sid] for sid in order_value)
    gaps = []
    for ds in cust_days.values():
        ds = sorted(ds)
        gaps += [(b - a).days for a, b in zip(ds, ds[1:])]
    first_day = {c: min(ds) for c, ds in cust_days.items()}
    new_by_month = Counter((d.year, d.month) for d in first_day.values())
    types = {c["id"]: clean_label(c["customer_type"]) or "?" for c in tables["tbl_pms_customers"]}
    type_rev, type_cust, type_vals = Counter(), defaultdict(set), defaultdict(list)
    for sid, value in order_value.items():
        t = types.get(order_cust[sid], "?")
        type_rev[t] += value
        type_cust[t].add(order_cust[sid])
        type_vals[t].append(value / value_med)
    by_type = {}
    for t, rev in type_rev.most_common():
        if len(type_cust[t]) >= min_group:
            by_type[t] = {"revenue_share": round(rev / total_rev, 4), "customers": len(type_cust[t]),
                          "orders_per_customer_median": median(cust_orders[c] for c in type_cust[t]),
                          "order_value_ratio_median": round(median(type_vals[t]), 4)}
            labels.add(t)
    customers_part = {
        "active": len(cust_rev), "repeat_share": round(sum(v >= 2 for v in cust_orders.values()) / len(cust_orders), 4),
        "revenue_concentration": concentration(cust_rev.values()),
        "orders_per_customer": quantiles(cust_orders.values()),
        "days_between_orders": quantiles(gaps),
        "new_per_month": [{"month": f"{y}-{m:02d}", "n": n} for (y, m), n in sorted(new_by_month.items())],
        "by_type": by_type,
    }

    # ---- danh mục
    group_rev, group_buyers = Counter(), defaultdict(set)
    plat_rev, plat_buyers, brand_rev, brand_buyers = Counter(), defaultdict(set), Counter(), defaultdict(set)
    for l in lines:
        group_rev[l["group"]] += l["rev"]
        group_buyers[l["group"]].add(l["cust"])
        plat_rev[l["platform"] or "Chưa phân loại"] += l["rev"]
        plat_buyers[l["platform"] or "Chưa phân loại"].add(l["cust"])
        brand_rev[l["brand"] or "Chưa phân loại"] += l["rev"]
        brand_buyers[l["brand"] or "Chưa phân loại"].add(l["cust"])
    by_group = {}
    for g, rev in group_rev.most_common():
        if len(group_buyers[g]) < min_group:
            continue
        gl = [l for l in lines if l["group"] == g]
        sku_price = defaultdict(list)
        for l in gl:
            sku_price[l["sku"]].append(l["price"])
        by_group[g] = {"revenue_share": round(rev / sum(group_rev.values()), 4), "skus_sold": len(sku_price),
                       "qty_per_line": quantiles([l["qty"] for l in gl]),
                       "unit_price_vnd": quantiles([l["price"] for l in gl], value_scale, 0),
                       "sku_median_price_vnd": quantiles([median(p) for p in sku_price.values()], value_scale, 0),
                       "selling_to_gross_ratio": quantiles([l["ratio"] for l in gl if l["ratio"]])}
        labels.add(g)
    sku_rev, sku_lines = Counter(), Counter()
    for l in lines:
        sku_rev[l["sku"]] += l["rev"]
        sku_lines[l["sku"]] += 1
    catalog_part = {
        "skus_sold": len(sku_rev), "sold_on_one_line_share": round(sum(v == 1 for v in sku_lines.values()) / len(sku_lines), 4),
        "revenue_concentration_by_sku": concentration(sku_rev.values(), (1, 5, 10, 20)),
        "by_group": by_group,
        "platform_share": labelled_shares(plat_rev, plat_buyers, 25, min_group, labels),
        "brand_share": labelled_shares(brand_rev, brand_buyers, 15, min_group, labels),
    }
    unit_counter = Counter((clean_label(it["unit"]) or "?").lower() for it in tables["tbl_pms_sale_items"])
    catalog_part["unit_share"] = {k: v for k, v in shares(unit_counter).items() if v >= 0.005}
    labels.update(catalog_part["unit_share"])

    # ---- báo giá
    quote_day = {q["id"]: day(q["created_at"]) for q in tables["tbl_pms_quotations"]}
    approved = {q["id"] for q in tables["tbl_pms_quotations"] if (q["status"] or "").lower() == "approved"}
    linked = {s["quotation_id"] for s in sales if s["quotation_id"]}
    lag = [(order_day[s["id"]] - quote_day[s["quotation_id"]]).days for s in vnd_sales
           if s["quotation_id"] in quote_day and quote_day[s["quotation_id"]]
           and 0 <= (order_day[s["id"]] - quote_day[s["quotation_id"]]).days <= 365]
    quotes_part = {"status_share": shares(Counter((q["status"] or "?").lower() for q in tables["tbl_pms_quotations"])),
                   "approved_to_order_conversion": round(len(approved & linked) / len(approved), 4) if approved else None,
                   "orders_with_quote_share": round(sum(bool(s["quotation_id"]) for s in sales) / len(sales), 4),
                   "quote_to_order_days": quantiles(lag)}

    # ---- mua hàng
    pos = [p for p in tables["tbl_pms_purchases"] if day(p["po_date"]) and valid_status(p["status"])
           and (purchases_from is None or day(p["po_date"]) >= purchases_from)]
    po_ids = {p["id"] for p in pos}
    po_items: dict[str, list[dict]] = defaultdict(list)
    for it in tables["tbl_pms_purchase_items"]:
        if it["purchase_id"] in po_ids:
            po_items[it["purchase_id"]].append(it)
    pos = [p for p in pos if po_items.get(p["id"])]
    po_day = {p["id"]: day(p["po_date"]) for p in pos}
    po_cur = {p["id"]: (p["currency"] or "VND").upper() for p in pos}
    po_fx = {p["id"]: p["exchange_rate"] for p in pos}
    po_vals = {p["id"]: num(p["sub_total"]) for p in pos if (p["currency"] or "VND") == "VND" and (num(p["sub_total"]) or 0) > 0}
    po_med = median(po_vals.values()) if po_vals else None
    lead_delivery, lead_receive, cost_by_sku = [], [], defaultdict(list)
    for pid, its in po_items.items():
        for it in its:
            for field, bucket in (("delivery_date", lead_delivery), ("receiving_date", lead_receive)):
                d = day(it[field])
                if d and 0 <= (d - po_day[pid]).days <= 365:
                    bucket.append((d - po_day[pid]).days)
            c = num(it["unit_price"])
            if c and c > 0 and it["internal_code"]:
                fx = num(po_fx.get(pid)) or 0
                cost_by_sku[it["internal_code"]].append(c if po_cur[pid] == "VND" else c * fx if fx > 0 else 0)
    sell_by_sku = defaultdict(list)
    for l in lines:
        sell_by_sku[l["sku"]].append(l["price"])
    margin = [median(sell_by_sku[k]) / median(c) for k, v in cost_by_sku.items() if k in sell_by_sku
              for c in [[x for x in v if x > 0]] if c]
    sup = Counter(p["supplier_id"] for p in pos)
    purchases_part = {
        "count_valid": len(pos), "monthly": month_series([(po_day[p["id"]], po_vals.get(p["id"])) for p in pos]),
        "lines_per_po": quantiles([len(po_items[p["id"]]) for p in pos]),
        "qty_per_line": quantiles([num(i["quantity"]) for its in po_items.values() for i in its if (num(i["quantity"]) or 0) > 0]),
        "po_value_ratio_to_median": quantiles([v / po_med for v in po_vals.values()]) if po_med else None,
        "po_value_vnd": quantiles(po_vals.values(), value_scale, 0),
        "currency_share": shares(Counter((p["currency"] or "?").upper() for p in pos)),
        "active_suppliers": len(sup), "supplier_concentration": concentration(sup.values(), (10, 20, 50)),
        "po_to_delivery_days": quantiles(lead_delivery), "po_to_receiving_days": quantiles(lead_receive),
        "sell_to_cost_ratio_per_sku": quantiles(margin),
    }
    labels.update(purchases_part["currency_share"])

    # ---- công nợ phải thu (chỉ có hóa đơn, không có phiếu thu)
    terms = []
    for e in tables["tbl_pms_accounting_debt_entries"]:
        if (e["partner_type"] or "").lower() == "customer":
            a, b = day(e["invoice_date"]), day(e["due_date"])
            if a and b and 0 <= (b - a).days <= 365:
                terms.append((b - a).days)
    term_share = {k: v for k, v in shares(Counter(terms)).items() if v >= 0.01}
    receivables_part = {"payment_terms_days": quantiles(terms), "payment_terms_share": term_share,
                        "payment_behavior": None}

    dates = [order_day[s["id"]] for s in vnd_sales]
    profile = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sales_date_range": [min(dates).isoformat(), max(dates).isoformat()],
            "min_group_size": min_group, "value_scale_applied": value_scale != 1.0,
            "purchases_from": purchases_from.isoformat() if purchases_from else None,
            "rows_read": {t: len(r) for t, r in tables.items()},
        },
        "include_domain": include_domain,
        "calendar": {"weekday_share": calendar_part["weekday_share"]},
        "orders": {k: orders_part[k] for k in ("count_valid", "status_share", "lines_per_order_share",
                                               "value_ratio_to_median", "non_vnd_share")},
        "customers": {k: v for k, v in customers_part.items() if k != "new_per_month"},
        "quotes": quotes_part,
        "purchases": {k: purchases_part[k] for k in ("count_valid", "lines_per_po", "po_value_ratio_to_median",
                                                     "currency_share", "active_suppliers", "supplier_concentration")},
        "receivables": receivables_part,
        "notes": [
            "Mặc định chỉ xuất HÀNH VI dùng chung cho mọi ngành (hình dạng đơn, độ tập trung khách, nhịp mua lại, báo giá, kỳ hạn thanh toán).",
            "Không có giá, thương hiệu, nhóm hàng, mùa vụ, biên lợi nhuận hay thời gian giao hàng của ngành gốc; phần đó chỉ có khi bật --include-domain.",
            "*_ratio_to_median: giá trị chia cho trung vị của chính tập đó, nên không lộ quy mô tiền thật.",
            "Mua hàng trước khi module mua hàng chạy thật là dữ liệu nhập lại không đầy đủ; dùng --purchases-from để loại.",
            "receivables chỉ có hóa đơn và hạn thanh toán, không có phiếu thu: hành vi trả chậm phải là giả định của simulator.",
            "customers.by_type dùng mã loại khách của hệ thống nguồn; cần hỏi công ty ý nghĩa từng mã.",
        ],
    }
    if include_domain:
        profile["notes"] += [
            "Mọi số tiền đã nhân hệ số bí mật nếu value_scale_applied = true; tỷ lệ và hình dạng phân phối không đổi.",
            "value_index: 1.0 = trung bình các tháng đủ dữ liệu; tháng complete = false (đầu/cuối kỳ) không dùng để chuẩn hóa.",
            "new_per_month của vài tháng đầu bị thổi phồng vì mọi khách đang hoạt động đều tính là mới.",
            "Mua hàng: giá mua = unit_price của dòng PO (đổi sang VND bằng tỷ giá của PO); sell_to_cost_ratio_per_sku là giá bán trung vị / giá mua trung vị của cùng một mã.",
            "selling_to_gross_ratio là giá bán chia gross_price_vnd của hệ thống nguồn; ý nghĩa kế toán của gross cần hỏi công ty.",
        ]
        profile["domain"] = {
            "calendar": {k: v for k, v in calendar_part.items() if k != "weekday_share"},
            "orders": {k: v for k, v in orders_part.items() if k in (
                "value_vnd", "qty_per_line", "selling_to_gross_ratio", "lead_time_days")},
            "new_per_month": customers_part["new_per_month"],
            "catalog": catalog_part,
            "purchases": {k: v for k, v in purchases_part.items() if k in (
                "monthly", "qty_per_line", "po_value_vnd", "po_to_delivery_days", "po_to_receiving_days",
                "sell_to_cost_ratio_per_sku")},
        }
    return profile, all_codes


# ----------------------------------------------------------------------- audit
def audit(profile: dict, forbidden: set[str]) -> list[str]:
    """Danh sách vi phạm; rỗng nghĩa là an toàn để ghi file."""
    problems: list[str] = []

    def check(s: str, path: str) -> None:
        if s in forbidden:
            problems.append(f"{path}: trùng mã sản phẩm gốc")
        if _EMAIL.search(s):
            problems.append(f"{path}: có địa chỉ email")
        if _LONG_DIGITS.search(s):
            problems.append(f"{path}: có dãy từ 7 chữ số liên tiếp")
        if "http" in s.lower():
            problems.append(f"{path}: có đường dẫn web")

    def walk(node, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                check(str(k), f"{path}/<khóa {k}>")
                walk(v, f"{path}/{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str):
            check(node, path)

    walk(profile, "")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", required=True, type=Path, help="file .sql hoặc .sql.gz")
    ap.add_argument("--out", type=Path, help="mặc định: profile.json cạnh file dump (ngoài repo)")
    ap.add_argument("--value-scale", type=float, default=1.0, help="hệ số nhân mọi số tiền (che doanh số thật)")
    ap.add_argument("--purchases-from", type=date.fromisoformat, help="chỉ lấy PO từ ngày này (YYYY-MM-DD)")
    ap.add_argument("--include-domain", action="store_true",
                    help="xuất thêm phần đặc thù ngành (giá, thương hiệu, mùa vụ, biên lãi); mặc định TẮT")
    ap.add_argument("--min-group", type=int, default=MIN_GROUP, help="số khách tối thiểu để in một nhãn")
    args = ap.parse_args()
    if args.value_scale <= 0:
        ap.error("--value-scale phải > 0")
    out = args.out or args.dump.resolve().parent / "profile.json"

    t0 = time.time()
    tables = read_dump(args.dump)
    print(f"Đọc xong sau {time.time() - t0:.0f}s: " + ", ".join(f"{t.removeprefix('tbl_pms_')}={len(r):,}" for t, r in tables.items()))
    profile, forbidden = build_profile(tables, args.value_scale, args.min_group, args.purchases_from, args.include_domain)
    problems = audit(profile, forbidden)
    if problems:
        print("AUDIT KHÔNG ĐẠT, không ghi file:", *problems[:20], sep="\n  ")
        return 2
    out.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Audit đạt. Đã ghi {out} ({out.stat().st_size / 1024:.0f} KB) sau {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
