"""Unit test cho Giai đoạn 4: Tầng 04.2 MCP Server Adapter & Tầng 08 Observability + Feedback Loop.

    .venv/Scripts/python -m unittest tests.test_stage4_mcp_observability -v
"""
from __future__ import annotations

import json
import unittest
from unittest import mock

from fastapi import HTTPException

from app.domain.models import Actor
from app.infrastructure import observability
from app.infrastructure.observability import ObservabilityCollector, TraceRecord
from app.presentation import mcp_server
from app.presentation.mcp_server import JsonRpcRequest, handle_rpc
from app.presentation.routers import observability as obs_router


class McpServerTests(unittest.TestCase):
    def setUp(self):
        self.admin = Actor(id=1, name="Admin", email="a@erp.local", roles=["SUPER_ADMIN"])
        self.tech = Actor(id=2, name="Tech", email="t@erp.local", roles=["TECHNICAL"], permissions={"ai.use"})

    def test_initialize_and_prompts(self):
        init = handle_rpc(self.admin, JsonRpcRequest(id=1, method="initialize"))
        self.assertEqual(init["jsonrpc"], "2.0")
        self.assertEqual(init["result"]["serverInfo"]["name"], "mcp-server-smart-erp")

        prompts = handle_rpc(self.admin, JsonRpcRequest(id=2, method="prompts/list"))
        names = {p["name"] for p in prompts["result"]["prompts"]}
        self.assertEqual(names, {"procurement_negotiation_prompt", "margin_guard_prompt", "debt_recovery_prompt"})

        got = handle_rpc(self.admin, JsonRpcRequest(
            id=3, method="prompts/get",
            params={"name": "margin_guard_prompt", "arguments": {"sku": "CFS-13VDM-COM", "customer_code": "DI-14998", "discount_percent": 20}},
        ))
        text = got["result"]["messages"][0]["content"]["text"]
        self.assertIn("CFS-13VDM-COM", text)
        self.assertIn("DI-14998", text)

    def test_mcp_tools_and_resources_enforce_rbac(self):
        # Admin thấy toàn bộ tools & resources
        admin_tools = handle_rpc(self.admin, JsonRpcRequest(id=1, method="tools/list"))["result"]["tools"]
        self.assertGreaterEqual(len(admin_tools), 30)
        admin_res = handle_rpc(self.admin, JsonRpcRequest(id=2, method="resources/list"))["result"]["resources"]
        self.assertEqual([r["uri"] for r in admin_res], ["erp://inventory/stock-summary"])

        # Tech chỉ có ai.use -> không thấy tài nguyên kho & bị chặn khi đọc/gọi tool tài chính
        tech_res = handle_rpc(self.tech, JsonRpcRequest(id=3, method="resources/list"))["result"]["resources"]
        self.assertEqual(tech_res, [])

        denied_read = handle_rpc(self.tech, JsonRpcRequest(
            id=4, method="resources/read", params={"uri": "erp://finance/customers/DI-14998/debt"},
        ))
        self.assertIn("error", denied_read)

        denied_call = handle_rpc(self.tech, JsonRpcRequest(
            id=5, method="tools/call", params={"name": "credit_risk_precheck", "arguments": {"customer_code": "DI-14998"}},
        ))
        self.assertTrue(denied_call["result"]["isError"])
        payload = json.loads(denied_call["result"]["content"][0]["text"])
        self.assertIn("loi", payload)

    def test_mcp_tool_call_succeeds_for_permitted_actor(self):
        res = handle_rpc(self.tech, JsonRpcRequest(
            id=6, method="tools/call",
            params={"name": "eoffice_doc_summarizer_dispatch", "arguments": {
                "title": "Đề nghị mua sắm gấp",
                "content": "Đề nghị mua bổ sung 20 bộ điều hòa cho đơn hàng dự án gấp tuần này.",
            }},
        ))
        self.assertFalse(res["result"]["isError"])
        data = json.loads(res["result"]["content"][0]["text"])
        self.assertIn("PURCHASE_MANAGER", data["tuyen_phe_duyet_de_xuat"][0])


class ObservabilityAndFeedbackTests(unittest.TestCase):
    def test_collector_computes_percentiles_cache_rate_and_tokens(self):
        col = ObservabilityCollector(max_traces=50)
        for ms, hit, intent, tin, tout in [
            (20, True, "sql", 0, 0),
            (400, False, "sql", 500, 100),
            (800, False, "ml", 700, 200),
            (1200, False, "copilot", 900, 300),
        ]:
            col.record(TraceRecord(
                correlation_id="c1", user_id=1, conversation_id=1, message_id=1,
                intent=intent, model="gpt-oss-120b", cache_hit=hit,
                tokens_in=tin, tokens_out=tout, total_latency_ms=ms,
            ))
        s = col.summary()
        self.assertEqual(s["total_requests"], 4)
        self.assertEqual(s["cache_hits"], 1)
        self.assertEqual(s["cache_hit_rate_pct"], 25.0)
        self.assertEqual(s["tokens_in_total"], 2100)
        self.assertEqual(s["tokens_out_total"], 600)
        self.assertEqual(s["latency_ms"]["p50"], 400)
        self.assertEqual(s["latency_ms"]["p95"], 1200)

    def test_observability_metrics_endpoint_requires_super_admin(self):
        sale = Actor(id=2, name="Sale", email="s@erp.local", roles=["SALE"], permissions={"ai.use"})
        with self.assertRaises(HTTPException) as ctx:
            obs_router.get_observability_metrics(actor=sale)
        self.assertEqual(ctx.exception.status_code, 403)

        admin = Actor(id=1, name="Admin", email="a@erp.local", roles=["SUPER_ADMIN"])
        with mock.patch.object(obs_router.store, "feedback_summary", return_value={"total": 5, "likes": 4, "dislikes": 1}):
            res = obs_router.get_observability_metrics(actor=admin)
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["feedback"]["likes"], 4)

    def test_feedback_endpoint_saves_rating(self):
        sale = Actor(id=2, name="Sale", email="s@erp.local", roles=["SALE"], permissions={"ai.use"})
        with mock.patch.object(obs_router.store, "upsert_feedback",
                               return_value={"message_id": 10, "conversation_id": 3, "rating": 1, "comment": None}):
            res = obs_router.submit_feedback(10, obs_router.FeedbackRequest(rating=1), actor=sale)
        self.assertTrue(res["success"])
        self.assertEqual(res["data"]["rating"], 1)


if __name__ == "__main__":
    unittest.main()
