"""Kiểm thử simulator/build_profile.py trên bản dump giả nhỏ. Chạy: python -m unittest discover -s tests -t ."""
from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from pathlib import Path

from simulator import build_profile as bp

CREATE = {
    "tbl_pms_sales": ["id", "sale_number", "customer_id", "status", "order_date", "currency", "quotation_id", "buyer"],
    "tbl_pms_sale_items": ["id", "sale_id", "internal_code", "platform", "brand", "unit", "quantity", "selling_price",
                           "gross_price_vnd", "lead_time_days", "explanation"],
    "tbl_pms_customers": ["id", "name", "customer_type", "tax_code", "email"],
    "tbl_pms_quotations": ["id", "status", "created_at"],
    "tbl_pms_purchases": ["id", "po_date", "supplier_id", "status", "currency", "exchange_rate", "sub_total"],
    "tbl_pms_purchase_items": ["id", "purchase_id", "internal_code", "quantity", "unit_price", "delivery_date",
                               "receiving_date"],
    "tbl_pms_accounting_debt_entries": ["id", "partner_type", "entry_type", "invoice_date", "due_date"],
    "users": ["id", "email", "password"],
}


def sql_value(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"


def make_dump(rows: dict[str, list[list]], path: Path) -> None:
    out = ["-- dump giả"]
    for table, cols in CREATE.items():
        out.append(f"DROP TABLE IF EXISTS `{table}`;")
        out.append(f"CREATE TABLE `{table}` (")
        out += [f"  `{c}` varchar(255) DEFAULT NULL," for c in cols]
        out += ["  PRIMARY KEY (`id`)", ") ENGINE=InnoDB;"]
        if rows.get(table):
            body = ",".join("(" + ",".join(sql_value(v) for v in r) + ")" for r in rows[table])
            out.append(f"INSERT INTO `{table}` VALUES {body};")
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def sample_rows(buyers: int = 6) -> dict[str, list[list]]:
    """6 khách × 2 đơn vòng bi (tháng 1 và 2/2025) + 1 khách duy nhất mua mỡ bôi trơn."""
    sales, items, customers = [], [], []
    sid = 0
    for c in range(1, buyers + 1):
        customers.append([c, f"Công ty 'Số {c}', (TNHH)", "EA", f"03{c:08d}", f"k{c}@congty.vn"])
        for month in (1, 2):
            sid += 1
            sales.append([sid, f"SO{sid}", c, "completed", f"2025-{month:02d}-10", "VND", None, "Nguyễn A"])
            items.append([sid, sid, f"6205-2RS-{c}", "Deep groove ball bearings", "SKF", "chiếc", 10, 100000 * c, 125000 * c, 7, "ghi chú, (có) dấu 'nháy'"])
    sid += 1
    customers.append([99, "Khách mỡ", "TA", None, None])
    sales.append([sid, f"SO{sid}", 99, "completed", "2025-02-20", "VND", None, None])
    items.append([sid, sid, "LGMT2-SECRET", "Grease", "SKF", "hộp", 3, 500000, 600000, 3, None])
    sales.append([sid + 1, "SOX", 1, "cancelled", "2025-02-21", "VND", None, None])
    items.append([sid + 1, sid + 1, "6205-2RS-1", "Bearing", "SKF", "chiếc", 1, 100000, 125000, 7, None])
    pos = [[1, "2025-12-05", 7, "completed", "VND", 1, 1000], [2, "2026-01-10", 7, "completed", "VND", 1, 250000],
           [3, "2026-01-12", 8, "completed", "USD", 25000, 8]]
    po_items = [[1, 1, "6205-2RS-1", 1, 10, None, None],              # giá rác của dữ liệu cũ, bị loại bởi purchases_from
                [2, 2, "6205-2RS-1", 5, 50000, "2026-02-01", None],   # bán 100000 → hệ số 2.0
                [3, 3, "6205-2RS-2", 2, 4, "2026-02-20", None]]       # 4 USD × 25000 = 100000, bán 200000 → hệ số 2.0
    return {"tbl_pms_sales": sales, "tbl_pms_sale_items": items, "tbl_pms_customers": customers,
            "tbl_pms_purchases": pos, "tbl_pms_purchase_items": po_items,
            "users": [[1, "admin@congty.vn", "bi-mat"]]}


class ReadDumpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "dump.sql.gz"

    def tearDown(self):
        self.tmp.cleanup()

    def test_doc_dung_gia_tri_co_dau_nhay_phay_ngoac_va_null(self):
        make_dump(sample_rows(), self.path)
        tables = bp.read_dump(self.path)
        item = tables["tbl_pms_sale_items"][0]
        self.assertEqual(["sale_id", "internal_code", "platform", "brand", "unit", "quantity", "selling_price",
                          "gross_price_vnd", "lead_time_days"], list(item))
        self.assertEqual("6205-2RS-1", item["internal_code"])
        self.assertEqual("100000", item["selling_price"])
        self.assertIsNone(tables["tbl_pms_sales"][-2]["quotation_id"])
        self.assertEqual(14, len(tables["tbl_pms_sales"]))         # 12 + 1 đơn mỡ + 1 đơn hủy

    def test_khong_doc_bang_nhay_cam_va_cot_ngoai_allow(self):
        make_dump(sample_rows(), self.path)
        tables = bp.read_dump(self.path)
        self.assertNotIn("users", tables)
        for rows in tables.values():
            for r in rows:
                self.assertFalse({"email", "tax_code", "name", "buyer", "explanation", "password"} & set(r))

    def test_bao_loi_khi_thieu_cot(self):
        make_dump(sample_rows(), self.path)
        text = gzip.open(self.path, "rt", encoding="utf-8").read().replace("`order_date`", "`ngay`")
        with gzip.open(self.path, "wt", encoding="utf-8") as f:
            f.write(text)
        with self.assertRaises(ValueError):
            bp.read_dump(self.path)


class BuildProfileTest(unittest.TestCase):
    def build(self, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "d.sql.gz"
            make_dump(sample_rows(), path)
            return bp.build_profile(bp.read_dump(path), **kw)

    def test_don_huy_bi_loai_va_dem_dung(self):
        profile, _ = self.build()
        self.assertEqual(13, profile["orders"]["count_valid"])       # 12 đơn vòng bi + 1 đơn mỡ, trừ đơn hủy
        self.assertEqual(7, profile["customers"]["active"])

    def test_nhan_it_khach_bi_gop_vao_khac(self):
        profile, _ = self.build(include_domain=True)
        catalog = profile["domain"]["catalog"]
        groups = catalog["by_group"]
        self.assertIn("Vòng bi và phụ kiện", groups)
        self.assertNotIn("Mỡ - dầu bôi trơn", groups)               # chỉ 1 khách mua < MIN_GROUP
        self.assertNotIn("Grease", catalog["platform_share"])
        self.assertIn("Khác", catalog["platform_share"])

    def test_mac_dinh_khong_co_phan_dac_thu_nganh(self):
        profile, _ = self.build()
        self.assertNotIn("domain", profile)
        self.assertNotIn("catalog", profile)
        text = json.dumps(profile, ensure_ascii=False)
        for word in ("Vòng bi", "platform", "brand", "value_vnd", "seasonality", "month_of_year",
                     "sell_to_cost", "selling_to_gross", "lead_time", "monthly"):
            self.assertNotIn(word, text)
        self.assertIn("lines_per_order_share", profile["orders"])
        self.assertIn("days_between_orders", profile["customers"])

    def test_value_scale_nhan_tien_nhung_khong_doi_ty_le(self):
        a, _ = self.build(include_domain=True)
        b, _ = self.build(value_scale=0.5, include_domain=True)
        self.assertAlmostEqual(a["domain"]["orders"]["value_vnd"]["p50"] * 0.5,
                               b["domain"]["orders"]["value_vnd"]["p50"], places=2)
        self.assertEqual(a["orders"]["value_ratio_to_median"], b["orders"]["value_ratio_to_median"])
        self.assertTrue(b["meta"]["value_scale_applied"])
        self.assertNotIn("0.5", str(b["meta"]))                      # không ghi hệ số vào file

    def test_he_so_gia_ban_tren_gia_mua_doi_usd_sang_vnd_va_loc_theo_ngay(self):
        profile, _ = self.build(purchases_from=bp.day("2026-01-01"), include_domain=True)
        self.assertEqual(2, profile["purchases"]["count_valid"])     # PO tháng 12/2025 bị loại
        ratio = profile["domain"]["purchases"]["sell_to_cost_ratio_per_sku"]
        self.assertEqual(2.0, ratio["p50"])
        self.assertEqual(2, ratio["n"])
        self.assertEqual("2026-01-01", profile["meta"]["purchases_from"])
        everything, _ = self.build(include_domain=True)               # không lọc: giá rác kéo lệch hệ số
        self.assertEqual(3, everything["purchases"]["count_valid"])
        self.assertNotEqual(2.0, everything["domain"]["purchases"]["sell_to_cost_ratio_per_sku"]["p99"])

    def test_thang_cuoi_chua_du_duoc_danh_dau(self):
        series = bp.month_series([(bp.day("2025-01-02"), 100.0), (bp.day("2025-02-10"), 100.0),
                                  (bp.day("2025-03-02"), 100.0)])
        self.assertEqual([True, True, False], [m["complete"] for m in series])
        self.assertEqual(1.0, series[0]["value_index"])
        late_start = bp.month_series([(bp.day("2025-01-20"), 100.0), (bp.day("2025-02-28"), 100.0)])
        self.assertFalse(late_start[0]["complete"])                 # dữ liệu bắt đầu giữa tháng


class AuditTest(unittest.TestCase):
    def test_profile_that_sach_duoc_qua(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "d.sql.gz"
            make_dump(sample_rows(), path)
            profile, codes = bp.build_profile(bp.read_dump(path))
        self.assertEqual([], bp.audit(profile, codes))
        text = str(profile)
        for secret in ("6205-2RS", "LGMT2-SECRET", "congty.vn", "Nguyễn", "03000000"):
            self.assertNotIn(secret, text)

    def test_audit_bat_email_so_dai_ma_san_pham_va_url(self):
        bad = {"a": "lien he k1@congty.vn", "b": ["0312345678"], "c": {"6205-2RS-1": 1}, "d": "https://x.vn"}
        problems = bp.audit(bad, {"6205-2RS-1"})
        self.assertEqual(4, len(problems))


if __name__ == "__main__":
    unittest.main()
