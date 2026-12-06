"""Cấu hình logging có cấu trúc cho ai-service: mọi bản ghi log đều kèm correlation_id, service và user_id."""
from __future__ import annotations

import logging
from contextvars import ContextVar

_user_id: ContextVar[str] = ContextVar("log_user_id", default="system")


def bind_log_user(user_id: int | str | None) -> None:
    _user_id.set(str(user_id) if user_id is not None else "system")


def current_log_user() -> str:
    return _user_id.get()


class ContextLogFilter(logging.Filter):
    """Tự động bổ sung correlation_id, service=ai-service và user_id vào mọi log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        from ..presentation.envelope import current_correlation_id

        record.correlation_id = current_correlation_id() or "-"
        record.service = "ai-service"
        record.user_id = current_log_user()
        return True


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s %(name)s [service=%(service)s correlation_id=%(correlation_id)s user_id=%(user_id)s]: %(message)s",
        )
    filt = ContextLogFilter()
    for handler in root.handlers:
        if not any(isinstance(f, ContextLogFilter) for f in handler.filters):
            handler.addFilter(filt)
