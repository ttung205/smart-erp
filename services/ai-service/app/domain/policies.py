"""Quy tắc kinh doanh dùng khi trợ lý báo giá và đánh giá biên lãi. Thuần Python, dễ unit test.

Các con số chính sách tập trung tại đây (không rải trong tool) để khi phòng kinh doanh đổi chính sách chỉ sửa một chỗ.
"""
from __future__ import annotations

# Chiết khấu cơ bản theo phân hạng khách hàng (%)
TIER_BASE_DISCOUNT = {"Distributor": 18.0, "Dealer": 12.0, "Project / Business": 10.0, "Retail": 0.0}
# Thưởng số lượng: đạt số lượng tối thiểu theo phân hạng thì cộng thêm VOLUME_BONUS_PCT
VOLUME_BONUS_MIN_QTY = {"Distributor": 20, "Dealer": 10, "Project / Business": 15, "Retail": 5}
VOLUME_BONUS_PCT = 2.0

SALES_VAT_RATE = 0.08          # VAT bán ra ngành gia dụng, điện máy
MARGIN_FLOOR_PCT = 5.0         # Sàn biên lãi gộp; thấp hơn phải có Trưởng phòng kinh doanh duyệt ngoại lệ

MARGIN_SAFE = "AN_TOAN"
MARGIN_LOW = "CANH_BAO_BIEN_THAP"
MARGIN_LOSS = "LO_VON"


def system_discount(customer_type: str | None, quantity: int) -> tuple[float, float]:
    """(chiết khấu cơ bản %, thưởng số lượng %) theo phân hạng khách và số lượng đặt."""
    base = TIER_BASE_DISCOUNT.get(customer_type or "", 0.0)
    min_qty = VOLUME_BONUS_MIN_QTY.get(customer_type or "")
    bonus = VOLUME_BONUS_PCT if min_qty is not None and quantity >= min_qty else 0.0
    return base, bonus


def discounted_price(list_price: float, discount_pct: float) -> float:
    """Đơn giá sau chiết khấu, làm tròn đến đồng."""
    return round(list_price * (1.0 - discount_pct / 100.0), 0)


def evaluate_margin(unit_price: float, cost_price: float) -> tuple[str, float]:
    """(trạng thái biên lãi, biên lãi gộp % trên giá bán)."""
    margin_pct = round((unit_price - cost_price) / unit_price * 100.0, 1) if unit_price > 0 else 0.0
    if unit_price < cost_price:
        return MARGIN_LOSS, margin_pct
    if margin_pct < MARGIN_FLOOR_PCT:
        return MARGIN_LOW, margin_pct
    return MARGIN_SAFE, margin_pct
