"""Tầng 04.2 — MCP Server Adapter (Model Context Protocol JSON-RPC 2.0 over HTTP, có kiểm soát JWT RBAC).

Cung cấp chuẩn:
- MCP Tools: toàn bộ công cụ ERP được lọc theo quyền JWT của người gọi (`available_tools` & `run_tool`).
- MCP Resources: `erp://inventory/stock-summary`, `erp://catalog/products/{sku}`, `erp://finance/customers/{code}/debt`.
- MCP Prompts: `procurement_negotiation_prompt`, `margin_guard_prompt`, `debt_recovery_prompt`.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..application.tools import available_tools, run_tool
from ..domain.models import Actor
from .deps import current_actor
from .envelope import ok

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "mcp-server-smart-erp", "version": "1.0.0"}

MCP_RESOURCES = [
    {
        "uri": "erp://inventory/stock-summary",
        "name": "Tổng quan tồn kho Smart ERP",
        "description": "Tình trạng tồn kho hiện tại và các mã sắp hết hàng từ kho phân tích.",
        "mimeType": "application/json",
        "permissions": ("inventory.view",),
    },
]

MCP_RESOURCE_TEMPLATES = [
    {
        "uriTemplate": "erp://catalog/products/{sku}",
        "name": "Chi tiết sản phẩm theo Internal Code",
        "description": "Tra cứu giá niêm yết, tồn kho và doanh số 90 ngày theo Internal Code.",
        "mimeType": "application/json",
        "permissions": ("catalog.view",),
    },
    {
        "uriTemplate": "erp://finance/customers/{code}/debt",
        "name": "Công nợ và thẩm định tín dụng khách hàng",
        "description": "Tổng dư nợ, nợ quá hạn và hạn mức tín dụng của khách hàng theo mã đối tác đầy đủ.",
        "mimeType": "application/json",
        "permissions": ("finance.view",),
    },
]

MCP_PROMPTS: dict[str, dict[str, Any]] = {
    "procurement_negotiation_prompt": {
        "name": "procurement_negotiation_prompt",
        "description": "Kịch bản phân tích nguồn hàng, biến động giá mua và đàm phán NCC trước khi lập PO.",
        "arguments": [{"name": "sku", "description": "Internal Code đầy đủ của sản phẩm", "required": True}],
        "template": (
            "Hãy dùng công cụ `procurement_fast_order` và `purchase_price_variance_alert` cho mã sản phẩm {sku}. "
            "So sánh giá nhập gần nhất của các nhà cung cấp, nêu rõ biến động giá bất thường >5%, số lượng đề xuất theo ML "
            "và đề xuất phương án đàm phán giá trước khi tạo đơn mua nháp (Draft PO)."
        ),
    },
    "margin_guard_prompt": {
        "name": "margin_guard_prompt",
        "description": "Kịch bản kiểm tra sàn biên lợi nhuận gộp 5% và đàm phán chiết khấu B2B.",
        "arguments": [
            {"name": "sku", "description": "Internal Code đầy đủ", "required": True},
            {"name": "customer_code", "description": "Mã khách hàng đầy đủ", "required": True},
            {"name": "discount_percent", "description": "Tỷ lệ chiết khấu khách đề nghị (%)", "required": False},
        ],
        "template": (
            "Hãy chạy `instant_quote_check` cho sản phẩm {sku} và khách hàng {customer_code} "
            "(chiết khấu thương lượng: {discount_percent}%). Đánh giá trạng thái biên lãi gộp so với sàn 5%, "
            "cảnh báo nếu bán lỗ vốn và đề xuất phương án tăng số lượng hoặc bán kèm phụ kiện để bù biên lãi."
        ),
    },
    "debt_recovery_prompt": {
        "name": "debt_recovery_prompt",
        "description": "Kịch bản thẩm định công nợ quá hạn và đề xuất biện pháp thu hồi nợ theo quy chế tín dụng.",
        "arguments": [{"name": "customer_code", "description": "Mã khách hàng đầy đủ", "required": True}],
        "template": (
            "Hãy chạy `credit_risk_precheck` cho khách hàng {customer_code} và tra cứu chính sách công nợ bằng "
            "`search_company_policy`. Tóm tắt dư nợ, số ngày quá hạn lớn nhất và đề xuất hành động cụ thể "
            "(nhắc nợ / chuyển COD / chuyển pháp chế)."
        ),
    },
}

_PRODUCT_URI_RE = re.compile(r"^erp://catalog/products/([^/]+)$")
_DEBT_URI_RE = re.compile(r"^erp://finance/customers/([^/]+)/debt$")

router = APIRouter(prefix="/mcp", tags=["MCP Server"])


class JsonRpcRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] | None = None


def _rpc_ok(req_id: str | int | None, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: str | int | None, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _read_resource(actor: Actor, uri: str) -> tuple[dict | None, str | None]:
    if uri == "erp://inventory/stock-summary":
        if not actor.can("inventory.view"):
            return None, "Không có quyền đọc tài nguyên tồn kho (cần inventory.view)"
        data = run_tool(actor, "inventory_status", {"mode": "low_stock", "limit": 15})
        return {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, default=str)}, None

    m_prod = _PRODUCT_URI_RE.match(uri)
    if m_prod:
        if not actor.can("catalog.view"):
            return None, "Không có quyền đọc tài nguyên sản phẩm (cần catalog.view)"
        data = run_tool(actor, "product_info", {"query": m_prod.group(1), "limit": 1})
        return {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, default=str)}, None

    m_debt = _DEBT_URI_RE.match(uri)
    if m_debt:
        if not actor.can("finance.view"):
            return None, "Không có quyền đọc tài nguyên công nợ (cần finance.view)"
        data = run_tool(actor, "credit_risk_precheck", {"customer_code": m_debt.group(1)})
        return {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, default=str)}, None

    return None, f"Không tìm thấy MCP Resource URI: {uri}"


def handle_rpc(actor: Actor, req: JsonRpcRequest) -> dict:
    """Xử lý đồng bộ một thông điệp MCP JSON-RPC 2.0 theo đúng quyền của actor."""
    params = req.params or {}
    method = req.method

    if method == "initialize":
        return _rpc_ok(req.id, {
            "protocolVersion": PROTOCOL_VERSION,
            "serverInfo": SERVER_INFO,
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
        })

    if method == "tools/list":
        tools = [
            {"name": t.name, "description": t.description, "inputSchema": t.parameters}
            for t in available_tools(actor)
        ]
        return _rpc_ok(req.id, {"tools": tools})

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not name:
            return _rpc_error(req.id, -32602, "Thiếu tên công cụ (params.name)")
        result = run_tool(actor, str(name), arguments if isinstance(arguments, dict) else {})
        return _rpc_ok(req.id, {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}],
            "isError": isinstance(result, dict) and "loi" in result,
        })

    if method == "resources/list":
        visible = [
            {k: v for k, v in r.items() if k != "permissions"}
            for r in MCP_RESOURCES if actor.can(*r["permissions"])
        ]
        return _rpc_ok(req.id, {"resources": visible})

    if method == "resources/templates/list":
        visible = [
            {k: v for k, v in r.items() if k != "permissions"}
            for r in MCP_RESOURCE_TEMPLATES if actor.can(*r["permissions"])
        ]
        return _rpc_ok(req.id, {"resourceTemplates": visible})

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if not uri:
            return _rpc_error(req.id, -32602, "Thiếu URI tài nguyên (params.uri)")
        content, err = _read_resource(actor, uri)
        if err:
            return _rpc_error(req.id, -32001, err)
        return _rpc_ok(req.id, {"contents": [content]})

    if method == "prompts/list":
        prompts = [
            {"name": p["name"], "description": p["description"], "arguments": p["arguments"]}
            for p in MCP_PROMPTS.values()
        ]
        return _rpc_ok(req.id, {"prompts": prompts})

    if method == "prompts/get":
        name = str(params.get("name") or "")
        prompt_def = MCP_PROMPTS.get(name)
        if not prompt_def:
            return _rpc_error(req.id, -32602, f"Không tìm thấy MCP Prompt: {name}")
        args = params.get("arguments") or {}
        rendered = prompt_def["template"].format(
            sku=args.get("sku", "<INTERNAL_CODE>"),
            customer_code=args.get("customer_code", "<CUSTOMER_CODE>"),
            discount_percent=args.get("discount_percent", "mặc định"),
        )
        return _rpc_ok(req.id, {
            "description": prompt_def["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": rendered}}],
        })

    return _rpc_error(req.id, -32601, f"Phương thức MCP không được hỗ trợ: {method}")


@router.post("")
async def mcp_rpc(req: JsonRpcRequest, actor: Actor = Depends(current_actor)):
    """Cổng JSON-RPC 2.0 chuẩn Model Context Protocol (yêu cầu Bearer JWT)."""
    return await asyncio.to_thread(handle_rpc, actor, req)


@router.get("/manifest")
def mcp_manifest(actor: Actor = Depends(current_actor)):
    """Trả nhanh danh mục Tools, Resources và Prompts khả dụng theo quyền của người dùng hiện tại."""
    return ok({
        "protocol_version": PROTOCOL_VERSION,
        "server": SERVER_INFO,
        "tools_count": len(available_tools(actor)),
        "tools": [t.name for t in available_tools(actor)],
        "resources": [r["uri"] for r in MCP_RESOURCES if actor.can(*r["permissions"])],
        "resource_templates": [r["uriTemplate"] for r in MCP_RESOURCE_TEMPLATES if actor.can(*r["permissions"])],
        "prompts": list(MCP_PROMPTS.keys()),
    })
