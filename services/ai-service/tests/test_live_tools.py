"""Tool tra cứu trực tiếp API service: đúng token người hỏi, đúng quyền, lỗi trả về dạng {"loi"}."""
from __future__ import annotations

import unittest
from unittest import mock

import httpx

from app import config
from app.application import router
from app.application.tools import LIVE_TOOL_NAMES, TOOL_BY_NAME, run_tool
from app.domain.models import Actor
from app.infrastructure import live_client

URLS = {name: f"http://{name}" for name in config.SERVICE_URLS}


def actor(*perms: str, token: str = "jwt-cua-toi") -> Actor:
    return Actor(id=7, name="Sale", email="s@erp.local", roles=["SALE"], permissions={"ai.use", *perms}, token=token)


def reply(status: int, body: dict | None = None):
    return lambda url, **kw: httpx.Response(status, json=body or {}, request=httpx.Request("GET", url))


@mock.patch.dict(config.SERVICE_URLS, URLS)
class LiveToolTests(unittest.TestCase):
    def test_forwards_user_token_and_drops_empty_params(self):
        body = {"success": True, "data": {"year": 2026, "opening_days": 12, "used_days": 3, "pending_days": 0,
                                          "remaining_days": 9}}
        with mock.patch.object(live_client.httpx, "get", side_effect=reply(200, body)) as get:
            result = run_tool(actor(), "leave_info", {"what": "balance", "year": None})
        self.assertEqual(result["con_lai"], 9)
        self.assertEqual(get.call_args.args[0], "http://eoffice/api/leave-balances/me")
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer jwt-cua-toi")
        self.assertEqual(get.call_args.kwargs["params"], {})

    def test_service_refusal_and_missing_token_become_loi(self):
        with mock.patch.object(live_client.httpx, "get", side_effect=reply(403)):
            self.assertIn("không có quyền", run_tool(actor(), "payslip_info", {})["loi"])
        with mock.patch.object(live_client.httpx, "get", side_effect=httpx.ConnectError("x")):
            self.assertIn("Không kết nối được", run_tool(actor(), "my_notifications", {})["loi"])
        self.assertIn("token", run_tool(actor(token=""), "approvals_inbox", {})["loi"])

    def test_permission_is_checked_before_any_request(self):
        with mock.patch.object(live_client.httpx, "get") as get:
            result = run_tool(actor(), "cash_bank_book", {"book": "cash"})
        self.assertIn("loi", result)
        get.assert_not_called()

    def test_cash_book_totals_and_balances_for_a_period(self):
        def row(day, receipt, payment, balance):
            return {"voucher_date": f"2026-11-{day}T00:00:00Z", "receipt": receipt, "payment": payment,
                    "balance": balance, "voucher_number": f"PT-{day}"}

        body = {"data": [row("01", 100, 0, 100), row("02", 50, 0, 150), row("03", 0, 30, 120)]}
        with mock.patch.object(live_client.httpx, "get", side_effect=reply(200, body)):
            result = run_tool(actor("finance.view"), "cash_bank_book", {"start_date": "2026-11-02"})
        self.assertEqual((result["so_du_dau_ky"], result["tong_thu"], result["tong_chi"], result["so_du_cuoi_ky"]),
                         ("100 đ", "50 đ", "30 đ", "120 đ"))
        self.assertEqual(result["giao_dich_moi_nhat"][0]["voucher_number"], "PT-03")

    def test_local_filter_reports_its_scope(self):
        body = {"data": [{"invoice_number": "INV-1", "invoice_date": "2026-11-09"}], "meta": {"total": 5000}}
        with mock.patch.object(live_client.httpx, "get", side_effect=reply(200, body)):
            result = run_tool(actor("invoice.view"), "sales_invoice_list", {"search": "INV-999"})
        self.assertEqual(result["so_ket_qua"], 0)
        self.assertIn("200", result["pham_vi"])

    def test_token_never_appears_in_repr(self):
        self.assertNotIn("jwt-cua-toi", repr(actor()))

    def test_router_sends_live_tools_only_when_asked(self):
        live = router.route(actor(), "Tôi còn bao nhiêu ngày phép?")
        self.assertEqual(live.intent, "live")
        self.assertIn("leave_info", {t.name for t in live.tools})
        general = router.route(actor("inventory.view"), "Hàng nào sắp hết")
        self.assertFalse({t.name for t in general.tools} & LIVE_TOOL_NAMES)
        self.assertLessEqual(LIVE_TOOL_NAMES, set(TOOL_BY_NAME))

    def test_live_keywords_do_not_steal_analytics_or_policy_questions(self):
        admin = Actor(id=1, name="Admin", email="a@erp.local", roles=["SUPER_ADMIN"])
        for question, needed in (("Bên cung cấp nào giao hàng chậm nhiều lần nhất?", "purchase_report"),
                                 ("Mỗi nhân viên kinh doanh bán được bao nhiêu quý 3?", "sales_report"),
                                 ("Khách muốn trả lại hàng thì xử lý thế nào?", "search_company_policy"),
                                 ("Công ty có hỗ trợ tiền gửi xe cho nhân viên không?", "search_company_policy")):
            self.assertIn(needed, {t.name for t in router.route(admin, question).tools}, question)


if __name__ == "__main__":
    unittest.main()
