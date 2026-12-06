"""Tiện ích dùng chung cho các tool: định dạng số tiền, khoảng thời gian, bộ lọc SQL, kết nối kho phân tích.

Mọi con số do SQL/Python tính; LLM chỉ chọn tool và diễn giải."""
from __future__ import annotations

import unicodedata
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ...infrastructure import db as database
from ...infrastructure import warehouse

SALES_PERMS = ("order.view", "report.view")


# ----------------------------------------------------------------- helpers
def unaccent(text: str | None) -> str:
    if not text:
        return ""
    text = text.replace("Đ", "D").replace("đ", "d")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn").lower()


def money(v: float | None) -> str:
    v = float(v or 0)
    sign = "-" if v < 0 else ""
    v = abs(v)
    if v >= 1e9:
        return f"{sign}{v / 1e9:,.2f} tỷ".replace(",", "X").replace(".", ",").replace("X", ".")
    if v >= 1e6:
        return f"{sign}{v / 1e6:,.1f} triệu".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}{v:,.0f} đ".replace(",", ".")


def pct(part: float, whole: float) -> str:
    return f"{part / whole * 100:.1f}%" if whole else "—"


def change(new: float, old: float) -> str:
    if not old:
        return "mới phát sinh" if new else "—"
    return f"{(new - old) / old * 100:+.1f}%"


_open_connections: ContextVar[list | None] = ContextVar("open_connections", default=None)


def db() -> database.Connection:
    """Mở kết nối đọc kho phân tích; run_tool đóng lại sau khi tool chạy xong."""
    con = warehouse.connect()
    connections = _open_connections.get()
    if connections is not None:
        connections.append(con)
    return con


def ua(expr: str) -> str:
    """Biểu thức SQL so khớp không phân biệt dấu: collation unicode_ci bỏ dấu và hoa/thường, riêng đ/Đ phải đổi tay."""
    return f"replace(replace({expr}, 'đ', 'd'), 'Đ', 'D')"


def as_of(con: database.Connection) -> date:
    """Ngày chốt dữ liệu của kho phân tích; kho chưa dựng thì lấy ngày hiện tại theo UTC."""
    value = warehouse.read_meta(con).get("as_of")
    return date.fromisoformat(value) if value else datetime.now(timezone.utc).date()


def period(con, start: str | None, end: str | None, default_days: int = 30) -> tuple[str, str]:
    end_d = date.fromisoformat(end) if end else as_of(con)
    start_d = date.fromisoformat(start) if start else end_d - timedelta(days=default_days - 1)
    return start_d.isoformat(), end_d.isoformat()


class Filters:
    """Ghép điều kiện lọc dùng chung cho các truy vấn doanh số."""

    def __init__(self):
        self.sql: list[str] = []
        self.args: list[Any] = []

    def like(self, column: str, value: str | None) -> None:
        if value:
            self.sql.append(f"{ua(column)} like ?")
            self.args.append(f"%{unaccent(value)}%")

    def eq(self, column: str, value: Any) -> None:
        if value not in (None, ""):
            self.sql.append(f"{column} = ?")
            self.args.append(value)

    @property
    def where(self) -> str:
        return (" and " + " and ".join(self.sql)) if self.sql else ""


def sales_filters(args: dict) -> Filters:
    f = Filters()
    f.like("p.category", args.get("category"))
    f.like("p.brand", args.get("brand"))
    f.eq("c.type", args.get("customer_type"))
    f.eq("c.region", args.get("region"))
    f.like("c.name || ' ' || c.code", args.get("customer"))
    f.like("p.sku || ' ' || p.name", args.get("product"))
    f.like("st.name", args.get("salesperson"))
    return f


SALES_JOIN = ("from fact_sales s join dim_product p on p.id = s.product_id "
              "left join dim_customer c on c.id = s.customer_id left join dim_staff st on st.id = s.salesperson_id")
GROUP_EXPR = {
    "month": "substr(s.date, 1, 7)", "week": "date_format(s.date, '%Y-W%u')", "day": "s.date",
    "category": "p.category", "brand": "p.brand", "product": "p.sku || ' - ' || p.name",
    "customer": "c.code || ' - ' || c.name", "customer_type": "c.type", "region": "c.region",
    "province": "c.province", "salesperson": "st.name", "none": "'Tổng'",
}
TIME_GROUPS = {"month", "week", "day"}

FILTER_PROPS = {
    "category": {"type": "string", "description": "e.g. Điều hòa, Tủ lạnh"},
    "brand": {"type": "string"},
    "customer_type": {"type": "string", "enum": ["Dealer", "Distributor", "Project / Business", "Retail"]},
    "region": {"type": "string", "enum": ["Bắc", "Trung", "Nam"]},
    "customer": {"type": "string", "description": "name or code"},
    "product": {"type": "string", "description": "Internal Code or name"},
    "salesperson": {"type": "string"},
}
DATE_PROPS = {
    "start_date": {"type": "string", "description": "YYYY-MM-DD"},
    "end_date": {"type": "string", "description": "YYYY-MM-DD, default = latest data date"},
}

def stock_rows(con, args: dict) -> tuple[list[dict], date]:
    today = as_of(con)
    d30, d90 = (today - timedelta(days=29)).isoformat(), (today - timedelta(days=89)).isoformat()
    f = Filters()
    f.like("p.category", args.get("category"))
    f.like("p.brand", args.get("brand"))
    f.like("p.sku || ' ' || p.name", args.get("product"))
    rows = con.execute(f"""
        select p.id, p.sku, p.name, p.category, p.brand, p.unit, p.cost_price, p.min_stock, p.status,
               coalesce(k.on_hand, 0) on_hand, coalesce(k.available, 0) available,
               coalesce((select sum(quantity) from fact_sales s where s.product_id = p.id and s.date >= ?), 0) q30,
               coalesce((select sum(quantity) from fact_sales s where s.product_id = p.id and s.date >= ?), 0) q90,
               (select max(date) from fact_sales s where s.product_id = p.id) last_sale,
               coalesce((select sum(qty_ordered - qty_received) from fact_po_line l where l.product_id = p.id
                         and l.status in ('Approved', 'PartiallyReceived')), 0) incoming,
               (select min(expected_date) from fact_po_line l where l.product_id = p.id
                         and l.status in ('Approved', 'PartiallyReceived')) next_arrival,
               sp.name supplier
        from dim_product p left join stock k on k.product_id = p.id left join dim_supplier sp on sp.id = p.supplier_id
        where 1 = 1{f.where}""", [d30, d90, *f.args]).fetchall()
    out = []
    for r in rows:
        rate = r["q90"] / 90
        out.append({**dict(r), "rate": rate, "cover": (r["available"] / rate) if rate else None})
    return out, today
