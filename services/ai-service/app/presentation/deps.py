"""Xác thực JWT HS256 do identity-service cấp và cung cấp FastAPI dependencies (Presentation Layer)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .. import config
from ..domain.models import Actor
from ..infrastructure.logging_setup import bind_log_user

# auto_error=False để tự trả 401 với thông báo tiếng Việt, thay vì 403 mặc định của FastAPI.
# Đồng thời OpenAPI sinh security scheme Bearer, Swagger hiện nút Authorize.
bearer_scheme = HTTPBearer(auto_error=False)


def _b64decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def verify_token(token: str) -> Actor:
    if not config.JWT_SECRET:
        raise HTTPException(500, detail="ai-service chưa cấu hình JWT_SECRET")
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = json.loads(_b64decode(header_b64))
        claims = json.loads(_b64decode(payload_b64))
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(401, detail="Token không hợp lệ")
    if header.get("alg") != "HS256":
        raise HTTPException(401, detail="Token không hợp lệ")
    expected = hmac.new(config.JWT_SECRET.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(expected, _b64decode(signature_b64)):
        raise HTTPException(401, detail="Chữ ký token không hợp lệ")
    if claims.get("iss") != config.JWT_ISSUER or not claims.get("sub"):
        raise HTTPException(401, detail="Token không hợp lệ")
    if int(claims.get("exp", 0)) <= time.time():
        raise HTTPException(401, detail="Phiên đăng nhập đã hết hạn")
    actor = Actor(
        id=int(claims["sub"]),
        name=claims.get("name", ""),
        email=claims.get("email", ""),
        roles=list(claims.get("roles") or []),
        permissions=set(claims.get("permissions") or []),
        token=token,
    )
    bind_log_user(actor.id)
    return actor


def current_actor(credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme)) -> Actor:
    if credentials is None:
        raise HTTPException(401, detail="Thiếu token đăng nhập")
    actor = verify_token(credentials.credentials)
    if not actor.can(config.REQUIRED_PERMISSION):
        raise HTTPException(403, detail="Bạn chưa được cấp quyền sử dụng trợ lý AI")
    return actor


def optional_actor(credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme)) -> Actor | None:
    """Trả về Actor nếu token hợp lệ, hoặc None nếu không có token."""
    if credentials is None:
        return None
    try:
        return verify_token(credentials.credentials)
    except HTTPException:
        return None


def require_analytics_actor(credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme)) -> Actor:
    """Xác thực JWT cho Dashboard Phân tích & BI (cần quyền ai.use, finance.view hoặc SUPER_ADMIN)."""
    if credentials is None:
        raise HTTPException(401, detail="Thiếu token xác thực JWT (Bearer token)")
    actor = verify_token(credentials.credentials)
    if not actor.can("ai.use", "finance.view"):
        raise HTTPException(403, detail="Tài khoản của bạn chưa được cấp quyền truy cập Dashboard Phân tích & BI")
    return actor
