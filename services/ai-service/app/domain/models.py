"""Mô hình miền của ai-service. Thuần Python: không import FastAPI, pymysql, httpx hay thư viện hạ tầng nào."""
from __future__ import annotations

from dataclasses import dataclass, field

SUPER_ADMIN = "SUPER_ADMIN"

ROLE_LABELS = {
    "SUPER_ADMIN": "Quản trị hệ thống", "SALE": "Nhân viên kinh doanh", "SALE_MANAGER": "Trưởng phòng kinh doanh",
    "PURCHASE": "Nhân viên mua hàng", "PURCHASE_MANAGER": "Trưởng phòng mua hàng", "LOGISTIC": "Nhân viên kho vận",
    "LOGISTIC_MANAGER": "Trưởng phòng kho vận", "FINANCE_ACCOUNTING": "Kế toán",
    "FINANCE_ACCOUNTING_MANAGER": "Kế toán trưởng", "TECHNICAL": "Kỹ thuật viên", "TECHNICAL_MANAGER": "Trưởng phòng kỹ thuật",
}


@dataclass
class Actor:
    """Người đang hỏi, dựng từ JWT của identity-service. Quyền của trợ lý không bao giờ vượt quyền của người này."""

    id: int
    name: str
    email: str
    roles: list[str] = field(default_factory=list)
    permissions: set[str] = field(default_factory=set)
    # JWT gốc, chỉ để gọi API service khác đúng quyền người này; không in ra log, không lưu
    token: str = field(default="", repr=False, compare=False)

    @property
    def is_super_admin(self) -> bool:
        return SUPER_ADMIN in self.roles

    def can(self, *codes: str) -> bool:
        """Có ít nhất một trong các quyền (Super Admin luôn được)."""
        return self.is_super_admin or any(c in self.permissions for c in codes)

    def role_labels(self) -> str:
        return ", ".join(ROLE_LABELS.get(r, r) for r in self.roles) or "nhân viên"
