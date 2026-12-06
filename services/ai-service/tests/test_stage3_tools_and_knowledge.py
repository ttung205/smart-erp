"""Unit test cho Giai đoạn 3: Kho tài liệu policy/, bảng stock_by_warehouse và 12 tools mở rộng đủ bộ 24 Tools MCP.

    .venv/Scripts/python -m unittest tests.test_stage3_tools_and_knowledge -v
"""
from __future__ import annotations

import sqlite3
import unittest
from datetime import date
from unittest import mock

from app.application.tools import TOOLS, run_tool
from app.domain.models import Actor
from app.infrastructure import knowledge, warehouse


class _SqliteAdapter:
    """Giả lập kết nối erp_analytics_db bằng SQLite in-memory (có UDF datediff) để test SQL tool không cần MySQL."""

    def __init__(self):
        self.raw = sqlite3.connect(":memory:")
        self.raw.row_factory = sqlite3.Row
        self.raw.create_function(
            "datediff", 2,
            lambda a, b: (date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days if a and b else None,
        )

    def execute(self, sql: str, params=None):
        return self.raw.execute(sql, list(params or ()))

    def close(self):
        self.raw.close()


def _seed_db() -> _SqliteAdapter:
    con = _SqliteAdapter()
    stmts = [
        "create table meta (meta_key text primary key, meta_value text)",
        "create table dim_product (id int primary key, sku text, model text, name text, category text, brand text, origin text, unit text, gross_price real, cost_price real, min_stock int, status text, created_at text, supplier_id int)",
        "create table dim_customer (id int primary key, code text, name text, type text, province text, region text, address text, tax_code text, phone text, email text, credit_limit real, status text, created_at text)",
        "create table dim_supplier (id int primary key, code text, name text, supplier_type text, supplier_group text, payment_terms text, email text, phone text, contact_person text, status text, notes text)",
        "create table stock (product_id int primary key, on_hand int, available int)",
        "create table stock_by_warehouse (warehouse_id int, product_id int, on_hand int, available int, primary key (warehouse_id, product_id))",
        "create table stock_move (date text, product_id int, doc_type text, doc_id text, delta int, move_id int, warehouse_id int, balance_after int, created_by int)",
        "create table fact_sales (date text, invoice_number text, order_id int, order_number text, customer_id int, product_id int, quantity real, unit_price real, revenue real, vat real, cost real, salesperson_id int, vat_invoiced int)",
        "create table fact_order_line (order_id int, product_id int, quantity real, delivered real, price real, discount real, subtotal real)",
        "create table fact_po_line (po_id int, po_code text, date text, expected_date text, status text, supplier_id int, currency text, product_id int, qty_ordered int, qty_received int, unit_cost real, first_receipt text, last_receipt text)",
        "create table receivable (customer_id int, invoice_number text, invoice_date text, due_date text, amount real, paid real, outstanding real, status text)",
    ]
    for s in stmts:
        con.execute(s)

    con.execute("insert into meta values ('as_of', '2026-09-30'), ('synced_at', '2026-09-30T00:00:00Z')")
    con.execute("insert into dim_supplier values (1, 'NCC-001', 'Daikin VN', 'Hãng', 'Lớn', '30 ngày', 'a@d.vn', '09', 'A', 'ACTIVE', '')")
    con.execute("insert into dim_product values (1, 'CFS-13VDM-COM', 'CFS', 'Điều hòa Comfee 1.5HP', 'Điều hòa', 'Comfee', 'VN', 'Bộ', 8990000, 6377000, 10, 'ACTIVE', '2026-01-01', 1)")
    con.execute("insert into dim_product values (2, 'ACC-ONGDONG-5M', 'OD', 'Ống đồng lắp đặt 5m', 'Phụ kiện', 'Toàn Phát', 'VN', 'Bộ', 600000, 380000, 20, 'ACTIVE', '2026-01-01', 1)")
    con.execute("insert into dim_customer values (1, 'DI-14998', 'Điện Máy Miền Bắc', 'Distributor', 'Hà Nội', 'Bắc', '', '', '', '', 200000000, 'ACTIVE', '2026-01-01')")
    con.execute("insert into dim_customer values (2, 'DE-99999', 'Đại lý Nợ Xấu', 'Dealer', 'Hà Nội', 'Bắc', '', '', '', '', 50000000, 'ACTIVE', '2026-01-01')")

    # Tồn kho: SP 1 có 50 ở kho 1 (dư > 2*10) và 2 ở kho 2 (thiếu < 10) -> đề xuất chuyển 8
    con.execute("insert into stock values (1, 52, 52), (2, 100, 100)")
    con.execute("insert into stock_by_warehouse values (1, 1, 50, 50), (2, 1, 2, 2), (1, 2, 100, 100)")
    # Sổ cái thẻ kho SP 1 chỉ có 50 -> lệch +2 so với bảng stock (52) để test cycle_count & reconcile
    con.execute("insert into stock_move values ('2026-09-01', 1, 'PURCHASE_RECEIPT', 'GR-1', 50, 1, 1, 50, 1)")
    con.execute("insert into stock_move values ('2026-09-01', 2, 'PURCHASE_RECEIPT', 'GR-2', 100, 2, 1, 100, 1)")

    # Doanh số 2 kỳ: kỳ trước 100tr (lãi 10tr), kỳ này 80tr (lãi 20tr) -> doanh thu giảm nhưng lợi nhuận tăng
    con.execute("insert into fact_sales values ('2026-08-15', 'INV-1', 1, 'SO-1', 1, 1, 10, 10000000, 100000000, 8000000, 90000000, 1, 1)")
    con.execute("insert into fact_sales values ('2026-09-15', 'INV-2', 2, 'SO-2', 1, 1, 8, 10000000, 80000000, 6400000, 60000000, 1, 1)")
    con.execute("insert into fact_sales values ('2026-09-20', 'INV-3', 3, 'SO-3', 1, 2, 5, 600000, 3000000, 240000, 1900000, 1, 1)")

    # Mua cùng đơn để test suggest_accessory_bundle
    con.execute("insert into fact_order_line values (2, 1, 8, 8, 7371800, 18, 58974400), (2, 2, 8, 8, 500000, 0, 4000000)")

    # PO: 1 PO đúng hạn, 1 PO nhận thiếu (10 đặt, 6 nhận) & dự kiến về trong 30 ngày tới
    con.execute("insert into fact_po_line values (1, 'PO-001', '2026-09-01', '2026-09-10', 'Completed', 1, 'VND', 1, 20, 20, 6377000, '2026-09-08', '2026-09-08')")
    con.execute("insert into fact_po_line values (2, 'PO-002', '2026-09-20', '2026-10-10', 'PartiallyReceived', 1, 'VND', 1, 10, 6, 6377000, '2026-09-28', '2026-09-28')")

    # Công nợ: KH 1 trong hạn (đến hạn 2026-10-15), KH 2 quá hạn 70 ngày
    con.execute("insert into receivable values (1, 'INV-2', '2026-09-15', '2026-10-15', 86400000, 0, 86400000, 'OPEN')")
    con.execute("insert into receivable values (2, 'INV-OLD', '2026-06-20', '2026-07-20', 60000000, 0, 60000000, 'OVERDUE')")
    return con


class KnowledgePolicyDocsTests(unittest.TestCase):
    def test_policy_and_3way_docs_are_loaded(self):
        files = knowledge._files()
        policy_files = [f for f in files if f.parent.name == "policy"]
        self.assertGreaterEqual(len(policy_files), 3)
        chunks = knowledge.load_chunks(files)
        sources = {c.meta["source"] for c in chunks}
        self.assertIn("docs/knowledge/policy/chinh-sach-chiet-khau-va-gia-ban.md", sources)
        self.assertIn("docs/knowledge/policy/chinh-sach-han-muc-cong-no.md", sources)
        self.assertIn("docs/knowledge/policy/chinh-sach-bao-hanh-va-doi-tra.md", sources)
        self.assertIn("docs/knowledge/business/doi-soat-3-ben.md", sources)


class Stage3NewToolsTests(unittest.TestCase):
    def setUp(self):
        self.admin = Actor(id=1, name="Admin", email="a@erp.local", roles=["SUPER_ADMIN"])
        self.tech = Actor(id=2, name="Tech", email="t@erp.local", roles=["TECHNICAL"], permissions={"ai.use"})

    def test_registry_has_at_least_24_tools(self):
        self.assertGreaterEqual(len(TOOLS), 30)

    def test_all_12_new_tools_execute_correctly(self):
        with mock.patch.object(warehouse, "connect", side_effect=_seed_db):
            # 03. supplier_scorecard_evaluate
            r03 = run_tool(self.admin, "supplier_scorecard_evaluate", {})
            self.assertEqual(r03["so_ncc_danh_gia"], 1)
            self.assertEqual(r03["dong"][0]["ma_ncc"], "NCC-001")

            # 05. resolve_matching_discrepancy
            r05 = run_tool(self.admin, "resolve_matching_discrepancy", {})
            self.assertEqual(r05["so_dong_sai_lech"], 1)
            self.assertEqual(r05["dong"][0]["po"], "PO-002")
            self.assertEqual(r05["dong"][0]["chenh_lech"], -4)

            # 08. inter_warehouse_transfer_plan
            r08 = run_tool(self.admin, "inter_warehouse_transfer_plan", {})
            self.assertEqual(r08["so_de_xuat"], 1)
            self.assertEqual(r08["dong"][0]["so_luong_de_xuat_chuyen"], 8)
            self.assertEqual(r08["action_schema"]["action_type"], "ACTION_CARD_TRANSFER")
            self.assertTrue(r08["action_schema"]["can_execute"])

            # 09. warehouse_slotting_rebalance
            r09 = run_tool(self.admin, "warehouse_slotting_rebalance", {})
            self.assertGreaterEqual(len(r09["dong"]), 2)

            # 10. cycle_count_dispatcher
            r10 = run_tool(self.admin, "cycle_count_dispatcher", {})
            self.assertEqual(r10["so_ma_can_kiem_ke"], 1)
            self.assertEqual(r10["dong"][0]["chenh_lech"], 2)

            # 13. create_sales_order_nlp (đa dòng)
            r13 = run_tool(self.admin, "create_sales_order_nlp", {
                "customer_code": "DI-14998",
                "items": [{"sku": "CFS-13VDM-COM", "quantity": 5}, {"sku": "ACC-ONGDONG-5M", "quantity": 5}],
            })
            self.assertEqual(r13["so_dong_hop_le"], 2)
            self.assertEqual(r13["action_schema"]["action_type"], "ACTION_CARD_SALES_ORDER_MULTI")

            # 14. suggest_accessory_bundle
            r14 = run_tool(self.admin, "suggest_accessory_bundle", {"sku": "CFS-13VDM-COM"})
            self.assertEqual(r14["so_goi_y"], 1)
            self.assertEqual(r14["danh_sach_ban_kem"][0]["sku"], "ACC-ONGDONG-5M")

            # 16. credit_risk_precheck
            r16_ok = run_tool(self.admin, "credit_risk_precheck", {"customer_code": "DI-14998", "proposed_order_amount": 10_000_000})
            self.assertEqual(r16_ok["quyet_dinh_de_xuat"], "APPROVE")
            r16_bad = run_tool(self.admin, "credit_risk_precheck", {"customer_code": "DE-99999", "proposed_order_amount": 10_000_000})
            self.assertEqual(r16_bad["quyet_dinh_de_xuat"], "BLOCK_LEGAL")

            # 19. cash_flow_forecast_30d
            r19 = run_tool(self.admin, "cash_flow_forecast_30d", {})
            self.assertEqual(len(r19["theo_tuan"]), 4)
            self.assertIn("86,4 triệu", r19["tong_thu_du_kien_30_ngay"])

            # 20. ledger_subledger_reconcile
            r20 = run_tool(self.admin, "ledger_subledger_reconcile", {})
            self.assertEqual(r20["doi_soat_ton_kho_tk156"]["trang_thai"], "CÓ CHÊNH LỆCH")
            self.assertEqual(r20["doi_soat_cong_no_tk131"]["trang_thai"], "KHỚP")

            # 21. executive_root_cause_bi
            r21 = run_tool(self.admin, "executive_root_cause_bi", {
                "period_a_start": "2026-08-01", "period_a_end": "2026-08-31",
                "period_b_start": "2026-09-01", "period_b_end": "2026-09-30",
            })
            self.assertIn("lợi nhuận gộp tăng", r21["ket_luan_nguyen_nhan"])

            # 24. eoffice_doc_summarizer_dispatch
            r24 = run_tool(self.tech, "eoffice_doc_summarizer_dispatch", {
                "title": "Tờ trình nới hạn mức công nợ khẩn",
                "content": "Đề xuất nới hạn mức công nợ cho đại lý DI-14998 thêm 100 triệu đồng để kịp giao hàng dự án.",
            })
            self.assertEqual(r24["muc_do_khan"], "Khẩn cấp")
            self.assertIn("FINANCE_ACCOUNTING_MANAGER", r24["tuyen_phe_duyet_de_xuat"][0])

    def test_rbac_blocks_unauthorized_new_tools(self):
        for tool_name in ("supplier_scorecard_evaluate", "inter_warehouse_transfer_plan",
                          "credit_risk_precheck", "executive_root_cause_bi"):
            res = run_tool(self.tech, tool_name, {})
            self.assertIn("loi", res)
            self.assertIn("can_quyen", res)


if __name__ == "__main__":
    unittest.main()
