"""So hành vi của simulator với profile.json (hành vi của công ty thật, đã ẩn danh).

    python -m simulator.compare_profile --profile E:/du-lieu-cong-ty/profile.json

Chỉ so khách B2B (đại lý, NPP, dự án): công ty thật không có khách lẻ tại quầy.
Chạy mô phỏng khô (không ghi DB). Cột "thật" lấy từ profile, cột "sim" tính từ chứng từ mô phỏng.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from . import config as C
from .build_profile import concentration, quantiles
from .engine import Simulation
from .masterdata import MasterData
from .run import DB


def sim_metrics(sim: Simulation) -> dict:
    orders = [o for o in sim.orders if o.customer.type != "Retail" and o.status not in ("CANCELLED", "REJECTED")]
    value = {o.id: o.subtotal for o in orders}
    med = median(value.values())
    by_cust, days = Counter(), defaultdict(set)
    for o in orders:
        by_cust[o.customer.id] += value[o.id]
        days[o.customer.id].add(o.day)
    gaps = []
    for ds in days.values():
        ds = sorted(ds)
        gaps += [(b - a).days for a, b in zip(ds, ds[1:])]
    n_orders = Counter(o.customer.id for o in orders)
    lines = Counter(min(len(o.lines), 20) for o in orders)
    weekday = Counter(o.day.weekday() for o in orders)
    quoted = [o for o in orders if o.quotation]
    quotes = [q for q in sim.quotations if q.customer.type != "Retail"]
    approved = [q for q in quotes if q.status in ("APPROVED", "CONVERTED")]
    return {
        "quote_conversion": sum(q.order is not None for q in approved) / len(approved),
        "orders": len(orders), "customers": len(by_cust),
        "repeat_share": sum(v >= 2 for v in n_orders.values()) / len(n_orders),
        "concentration": concentration(by_cust.values()),
        "gaps": quantiles(gaps), "orders_per_customer": quantiles(n_orders.values()),
        "value_ratio": quantiles([v / med for v in value.values()]),
        "lines_share": {k: v / len(orders) for k, v in sorted(lines.items())},
        "orders_with_quote": len(quoted) / len(orders),
        "quote_lag": quantiles([(o.day - o.quotation.day).days for o in quoted]),
        "weekday": {k: v / len(orders) for k, v in sorted(weekday.items())},
    }


def row(label: str, real, sim, fmt: str = "{:.3f}") -> None:
    f = lambda x: "-" if x is None else fmt.format(x)
    print(f"  {label:<26}{f(real):>10}{f(sim):>10}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True, type=Path)
    args = ap.parse_args()
    real = json.loads(args.profile.read_text(encoding="utf-8"))
    sim = Simulation(MasterData(DB["identity"]))
    sim.run()
    s = sim_metrics(sim)
    rc, rcu, ro = real["customers"], real["customers"], real["orders"]
    print(f"{'':<28}{'thật':>10}{'sim':>10}")
    row("đơn B2B / khách active", ro["count_valid"] / rc["active"], s["orders"] / s["customers"], "{:.1f}")
    row("khách mua lại >= 2 đơn", rc["repeat_share"], s["repeat_share"])
    for k in ("top1pct", "top5pct", "top20pct", "top50pct"):
        row(f"doanh thu {k}", rc["revenue_concentration"][k], s["concentration"][k])
    for p in ("p25", "p50", "p75", "p90"):
        row(f"ngày giữa 2 đơn {p}", rc["days_between_orders"][p], s["gaps"][p], "{:.1f}")
    for p in ("p50", "p90", "p99"):
        row(f"giá trị đơn/trung vị {p}", ro["value_ratio_to_median"][p], s["value_ratio"][p], "{:.2f}")
    for k in ("1", "2", "3", "4", "5"):
        row(f"đơn có {k} dòng", ro["lines_per_order_share"].get(k), s["lines_share"].get(int(k), 0.0))
    row("đơn có báo giá", real["quotes"]["orders_with_quote_share"], s["orders_with_quote"])
    row("báo giá duyệt → thành đơn", real["quotes"]["approved_to_order_conversion"], s["quote_conversion"])
    for p in ("p50", "p75", "p90"):
        row(f"báo giá→đơn ngày {p}", real["quotes"]["quote_to_order_days"][p], s["quote_lag"][p], "{:.1f}")
    wd = real["calendar"]["weekday_share"]
    for i, name in ((0, "T2"), (4, "T6"), (5, "T7"), (6, "CN")):
        row(f"tỷ trọng đơn {name}", wd.get(str(i)), s["weekday"].get(i, 0.0))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
