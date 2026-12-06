"""Unit test cho Giai đoạn 1: Clean Architecture, Domain Policies, RBAC Tools, UTC, Local LLM & Structured Logging.

    .venv/Scripts/python -m unittest tests.test_stage1_architecture -v
"""
from __future__ import annotations

import logging
import unittest
from datetime import datetime, timezone
from unittest import mock

import httpx

from app import config
from app.application.tools import TOOL_SCOPE, TOOLS, available_tools, run_tool
from app.domain import policies
from app.domain.models import Actor
from app.infrastructure import db, llm, store
from app.infrastructure.logging_setup import ContextLogFilter, bind_log_user
from app.presentation.envelope import bind_correlation_id


class DomainPoliciesTests(unittest.TestCase):
    def test_discount_tiers_and_volume_bonus(self):
        self.assertEqual(policies.system_discount("Distributor", 10), (18.0, 0.0))
        self.assertEqual(policies.system_discount("Distributor", 20), (18.0, 2.0))
        self.assertEqual(policies.system_discount("Dealer", 10), (12.0, 2.0))
        self.assertEqual(policies.system_discount("Retail", 5), (0.0, 2.0))
        self.assertEqual(policies.system_discount("Unknown", 99), (0.0, 0.0))

    def test_margin_evaluation_scenarios(self):
        # Kịch bản 5: giá niêm yết 8.990.000, CK 35% -> 5.843.500 < giá vốn 6.377.000 => LO_VON (-9.1%)
        unit_price = policies.discounted_price(8_990_000, 35.0)
        self.assertEqual(unit_price, 5_843_500)
        status, pct = policies.evaluate_margin(unit_price, 6_377_000)
        self.assertEqual(status, policies.MARGIN_LOSS)
        self.assertEqual(pct, -9.1)

        # Biên thấp (< 5%)
        status_low, pct_low = policies.evaluate_margin(6_600_000, 6_377_000)
        self.assertEqual(status_low, policies.MARGIN_LOW)
        self.assertLess(pct_low, policies.MARGIN_FLOOR_PCT)

        # An toàn (>= 5%)
        status_ok, pct_ok = policies.evaluate_margin(7_371_800, 6_377_000)
        self.assertEqual(status_ok, policies.MARGIN_SAFE)
        self.assertEqual(pct_ok, 13.5)


class ToolsRbacTests(unittest.TestCase):
    def test_every_tool_has_scope_label(self):
        missing = [t.name for t in TOOLS if t.name not in TOOL_SCOPE]
        self.assertEqual(missing, [], f"Thiếu TOOL_SCOPE cho: {missing}")

    def test_available_tools_filters_by_permissions(self):
        tech = Actor(id=99, name="Tech", email="tech@erp.local", roles=["TECHNICAL"], permissions={"ai.use"})
        names = {t.name for t in available_tools(tech)}
        self.assertIn("search_company_policy", names)
        self.assertNotIn("procurement_fast_order", names)
        self.assertNotIn("instant_quote_check", names)
        self.assertNotIn("sales_report", names)

    def test_run_tool_rejects_unauthorized_actor(self):
        tech = Actor(id=99, name="Tech", email="tech@erp.local", roles=["TECHNICAL"], permissions={"ai.use"})
        res = run_tool(tech, "instant_quote_check", {"sku": "CFS-13VDM-COM", "customer_code": "DI-14998"})
        self.assertIn("loi", res)
        self.assertIn("can_quyen", res)


class UtcAndLoggingTests(unittest.TestCase):
    def test_db_to_text_formats_datetime_as_utc_iso_z(self):
        dt = datetime(2026, 10, 5, 14, 30, 0)
        self.assertEqual(db.to_text(dt), "2026-10-05T14:30:00Z")

    def test_store_now_uses_utc(self):
        before = datetime.now(timezone.utc).replace(microsecond=0)
        now_str = store._now()
        after = datetime.now(timezone.utc).replace(microsecond=0)
        parsed = datetime.strptime(now_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        self.assertGreaterEqual(parsed, before)
        self.assertLessEqual(parsed, after)

    def test_context_log_filter_attaches_required_fields(self):
        bind_correlation_id("corr-test-123")
        bind_log_user(42)
        record = logging.LogRecord("ai.test", logging.INFO, __file__, 1, "msg", (), None)
        self.assertTrue(ContextLogFilter().filter(record))
        self.assertEqual(record.correlation_id, "corr-test-123")
        self.assertEqual(record.service, "ai-service")
        self.assertEqual(record.user_id, "42")


def _run_coro(coro):
    """Chạy coroutine không cần tạo loopback socketpair (hữu ích khi test mock hoàn toàn không I/O)."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("Coroutine chờ I/O thật ngoài dự kiến")


class LocalLlmTests(unittest.TestCase):
    def test_local_endpoint_allows_empty_api_key_and_returns_usage(self):
        captured: dict = {}

        class FakeAsyncClient:
            def __init__(self, *, base_url, timeout, headers):
                captured["base_url"] = base_url
                captured["headers"] = headers

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return None

            async def post(self, path, json):
                captured["path"] = path
                captured["body"] = json
                return httpx.Response(200, json={
                    "model": "qwen2.5:14b",
                    "choices": [{"message": {"role": "assistant", "content": "Xin chào"}}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 15, "total_tokens": 135},
                })

        with mock.patch.object(config, "GROQ_API_KEY", ""), \
                mock.patch.object(config, "GROQ_BASE_URL", "http://ollama:11434/v1"), \
                mock.patch.object(config, "GROQ_MODEL", "qwen2.5:14b"), \
                mock.patch.object(config, "GROQ_FALLBACK_MODELS", []), \
                mock.patch.object(llm.httpx, "AsyncClient", FakeAsyncClient):
            res = _run_coro(llm.chat([{"role": "user", "content": "hi"}]))

        self.assertEqual(res.message["content"], "Xin chào")
        self.assertEqual(res.model, "qwen2.5:14b")
        self.assertEqual(res.prompt_tokens, 120)
        self.assertEqual(res.completion_tokens, 15)
        self.assertEqual(res.total_tokens, 135)
        self.assertEqual(captured["base_url"], "http://ollama:11434/v1")
        self.assertNotIn("Authorization", captured["headers"])

    def test_groq_cloud_requires_api_key(self):
        with mock.patch.object(config, "GROQ_API_KEY", ""), \
                mock.patch.object(config, "GROQ_BASE_URL", "https://api.groq.com/openai/v1"):
            with self.assertRaises(llm.LLMError) as ctx:
                _run_coro(llm.chat([{"role": "user", "content": "hi"}]))
        self.assertEqual(ctx.exception.status, 500)


if __name__ == "__main__":
    unittest.main()
