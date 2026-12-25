"""Đọc API nghiệp vụ của các service bằng chính JWT của người đang hỏi (chỉ GET).

Dùng cho dữ liệu cá nhân hoặc cần tức thời (phép, lương, việc chờ duyệt, chứng từ...) không có trong kho phân tích.
Quyền và phạm vi dữ liệu do service đích quyết định, ai-service không dùng internal key ở đây."""
from __future__ import annotations

import httpx

from .. import config
from ..domain.models import Actor


class LiveError(Exception):
    """Không đọc được dữ liệu; thông điệp đủ để trợ lý nói lại với người dùng."""


def get(actor: Actor, service: str, path: str, params: dict | None = None):
    """Trả về nguyên thân JSON của service (envelope {success, data, ...})."""
    base = config.SERVICE_URLS.get(service, "")
    if not base:
        raise LiveError(f"Chưa cấu hình địa chỉ {service}-service")
    if not actor.token:
        raise LiveError("Phiên hiện tại không có token đăng nhập nên không đọc được dữ liệu này")
    headers = {"Authorization": f"Bearer {actor.token}", "Accept": "application/json"}
    from ..presentation.envelope import current_correlation_id  # import muộn như logging_setup, tránh vòng lặp

    if correlation_id := current_correlation_id():
        headers["X-Correlation-Id"] = correlation_id
    query = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    try:
        response = httpx.get(base + path, params=query, headers=headers, timeout=config.LIVE_API_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        raise LiveError(f"Không kết nối được {service}-service") from exc
    if response.status_code == 401:
        raise LiveError("Phiên đăng nhập đã hết hạn")
    if response.status_code == 403:
        raise LiveError("Người dùng không có quyền xem dữ liệu này")
    if response.status_code == 404:
        raise LiveError("Không tìm thấy dữ liệu")
    if response.status_code >= 400:
        raise LiveError(f"{service}-service trả lỗi {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise LiveError(f"{service}-service trả dữ liệu không đọc được") from exc
