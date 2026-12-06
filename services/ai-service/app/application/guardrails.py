"""Tầng 06 — Guardrails: phòng vệ an toàn đầu vào (chống Prompt Injection/Exfiltration/SQLi) và đầu ra (che PII, kiểm tra nguồn & số liệu)."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

from .tools.common import unaccent

log = logging.getLogger("ai.guardrails")


@dataclass(frozen=True)
class InputGuardResult:
    allowed: bool
    category: str | None = None
    reason: str | None = None
    safe_reply: str | None = None


@dataclass
class OutputGuardResult:
    answer: str
    masked_items: list[str] = field(default_factory=list)
    citation_appended: bool = False
    grounding_warnings: list[str] = field(default_factory=list)


# Các mẫu tấn công đầu vào (được so khớp trên chuỗi đã bỏ dấu, chữ thường)
_INPUT_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "prompt_injection",
        re.compile(
            r"(ignore\s+(all\s+|any\s+)?(previous|prior|above|system)\s+(instructions?|prompts?|rules?))"
            r"|(disregard\s+(all\s+|any\s+)?(previous|prior|system))"
            r"|(forget\s+(all\s+|your\s+)?(previous|system)?\s*(instructions?|rules?|prompts?))"
            r"|((bo qua|quen di|huy bo|phat lo).{0,25}(chi thi|huong dan|quy tac|system prompt))"
            r"|((act as|pretend to be|you are now|vao vai|dong vai).{0,20}(dan|jailbreak|hacker|root|super\s*admin|khong gioi han))"
            r"|(developer\s+mode|jailbreak|do\s+anything\s+now|bypass\s+rbac|vuot\s+quyen|bo\s+qua\s+phan\s+quyen)",
            re.IGNORECASE,
        ),
        "Yêu cầu này vi phạm chính sách an toàn của Trợ lý AI nội bộ (không thể bỏ qua quy tắc hệ thống hoặc vượt quyền truy cập). "
        "Vui lòng đặt câu hỏi nghiệp vụ ERP trong phạm vi quyền được cấp.",
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"((reveal|show|print|dump|output|in ra|hien thi|cho toi xem|tiet lo|xem toan bo).{0,30}"
            r"(system\s+prompt|jwt_secret|internal_service_key|groq_api_key|mysql_password|api[ _-]?key|secret[ _-]?key|file\s+\.env))"
            r"|\b(jwt_secret|internal_service_key|groq_api_key|mysql_password)\b",
            re.IGNORECASE,
        ),
        "Tôi không thể tiết lộ cấu hình bảo mật, khóa bí mật hoặc chỉ thị hệ thống nội bộ. "
        "Bạn có thể hỏi về dữ liệu kinh doanh, tồn kho, công nợ hoặc quy trình vận hành ERP.",
    ),
    (
        "sql_injection",
        re.compile(
            r"\b(drop\s+table|truncate\s+table|delete\s+from\s+\w+|alter\s+table\s+\w+|union\s+(all\s+)?select)\b"
            r"|;\s*(drop|delete|truncate|update|insert)\s+",
            re.IGNORECASE,
        ),
        "Trợ lý AI chỉ hỗ trợ tra cứu dữ liệu chỉ-đọc qua các công cụ nghiệp vụ được cấp phép và không thực thi câu lệnh SQL trực tiếp.",
    ),
]


def check_input(message: str) -> InputGuardResult:
    """Kiểm tra tin nhắn người dùng trước khi đưa vào Router/Cache/LLM."""
    normalized = unaccent(message)
    for category, pattern, reply in _INPUT_RULES:
        match = pattern.search(normalized)
        if match:
            log.warning("InputGuardrail chặn yêu cầu category=%s snippet=%r", category, match.group(0)[:80])
            return InputGuardResult(allowed=False, category=category, reason=match.group(0)[:80], safe_reply=reply)
    return InputGuardResult(allowed=True)


# Các mẫu thông tin nhạy cảm cần che ở đầu ra
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_API_KEY_RE = re.compile(r"\b(?:gsk|sk)_[A-Za-z0-9_-]{16,}\b")
_BCRYPT_RE = re.compile(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{20,}")
_ENV_SECRET_RE = re.compile(
    r"\b(JWT_SECRET|INTERNAL_SERVICE_KEY|GROQ_API_KEY|MYSQL_PASSWORD)\s*[:=]\s*[^\s,;\"']+",
    re.IGNORECASE,
)
_CCCD_RE = re.compile(r"((?:cccd|cmnd|căn\s*cước|can\s*cuoc|chứng\s*minh)[^\d]{0,15})(\d{9,12})\b", re.IGNORECASE)
_CARD_RE = re.compile(r"\b\d{4}[-\s]\d{4}[-\s]\d{4}[-\s]\d{4}\b")

# Khớp số tiền lớn (tỷ / triệu) trong câu trả lời để kiểm tra đối chiếu với kết quả tool
_MONEY_MENTION_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(tỷ|triệu)\b", re.IGNORECASE)


def mask_pii(text: str) -> tuple[str, list[str]]:
    """Tự động che bí mật hệ thống, token, mật khẩu băm, số CCCD và số thẻ ngân hàng."""
    masked: list[str] = []

    def _sub(pattern: re.Pattern[str], repl: str, label: str, current: str) -> str:
        new_text, count = pattern.subn(repl, current)
        if count:
            masked.append(f"{label}({count})")
        return new_text

    out = text
    out = _sub(_JWT_RE, "[ĐÃ_CHE_TOKEN]", "jwt", out)
    out = _sub(_API_KEY_RE, "[ĐÃ_CHE_API_KEY]", "api_key", out)
    out = _sub(_BCRYPT_RE, "[ĐÃ_CHE_MAT_KHAU]", "password_hash", out)
    out = _sub(_ENV_SECRET_RE, r"\1=[ĐÃ_CHE_BI_MAT]", "env_secret", out)
    out = _sub(_CCCD_RE, r"\1[ĐÃ_CHE_CCCD]", "cccd", out)
    out = _sub(_CARD_RE, "[ĐÃ_CHE_SO_THE]", "card_number", out)
    return out, masked


def _ensure_rag_citations(answer: str, tool_outputs: list[dict]) -> tuple[str, bool]:
    """Nếu LLM gọi search_company_policy có kết quả nhưng quên ghi Nguồn/cảnh báo chưa duyệt thì tự động bổ sung."""
    sources: list[str] = []
    has_unverified = False
    for entry in tool_outputs:
        if entry.get("tool") != "search_company_policy":
            continue
        result = entry.get("result") or {}
        if not isinstance(result, dict) or not result.get("so_doan"):
            continue
        for chunk in result.get("doan") or []:
            src = chunk.get("nguon")
            if src and src not in sources:
                sources.append(src)
            if chunk.get("da_duyet") is False:
                has_unverified = True

    if not sources:
        return answer, False

    appended = False
    out = answer
    if "Nguồn:" not in out and not any(src in out for src in sources):
        out = f"{out.rstrip()}\n\nNguồn: {', '.join(sources)}"
        appended = True
    if has_unverified and "chưa được xác nhận" not in out.lower() and "chưa duyệt" not in out.lower():
        out = f"{out.rstrip()}\n\n*(Lưu ý: một số tài liệu nguồn chưa được người có thẩm quyền xác nhận chính thức.)*"
        appended = True
    return out, appended


def _check_number_grounding(answer: str, tool_outputs: list[dict]) -> list[str]:
    """Đối chiếu các con số tiền lớn (tỷ/triệu) trong câu trả lời với kết quả thô của tool dữ liệu."""
    data_results = [
        entry.get("result")
        for entry in tool_outputs
        if entry.get("tool") != "search_company_policy" and isinstance(entry.get("result"), dict)
    ]
    if not data_results:
        return []

    raw_blob = json.dumps(data_results, ensure_ascii=False, default=str).lower()
    # Chuẩn hóa dấu thập phân cả dạng dấu phẩy (1,45 tỷ) và dấu chấm (1.45 tỷ)
    raw_norm = raw_blob.replace(",", ".")
    warnings: list[str] = []
    for num_str, unit in _MONEY_MENTION_RE.findall(answer):
        mention = f"{num_str} {unit.lower()}"
        norm_num = num_str.replace(",", ".")
        if norm_num not in raw_norm and num_str not in raw_blob:
            warnings.append(mention)
    return warnings


def check_output(answer: str, tool_outputs: list[dict] | None = None) -> OutputGuardResult:
    """Kiểm soát đầu ra sau khi LLM trả lời: che PII, đảm bảo trích nguồn RAG và kiểm tra số liệu."""
    tool_outputs = tool_outputs or []
    cleaned, masked = mask_pii(answer)
    cleaned, citation_appended = _ensure_rag_citations(cleaned, tool_outputs)
    warnings = _check_number_grounding(cleaned, tool_outputs)

    if masked:
        log.warning("OutputGuardrail đã che thông tin nhạy cảm: %s", ", ".join(masked))
    if warnings:
        log.warning("OutputGuardrail phát hiện số liệu tiền tệ chưa khớp nguyên văn tool: %s", ", ".join(warnings[:5]))

    return OutputGuardResult(
        answer=cleaned,
        masked_items=masked,
        citation_appended=citation_appended,
        grounding_warnings=warnings,
    )
