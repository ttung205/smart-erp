"""Tham số kinh doanh của công ty mô phỏng.

Công ty: nhà phân phối thiết bị gia dụng đặt kho tại Hà Nội, bán cho đại lý,
nhà phân phối cấp dưới, khách dự án và khách lẻ trên toàn quốc.
Mọi số liệu ở đây là giả định, chỉnh tại đây để đổi "tính cách" của dữ liệu.
"""
from datetime import date

SEED = 20251001

START_DATE = date(2024, 10, 1)   # dữ liệu từ 01/10/2024 đến hôm qua so với lúc chạy mô phỏng (09/11/2026)
END_DATE = date(2026, 11, 9)     # ngày cuối cùng có chứng từ

# --- Lịch làm việc ---------------------------------------------------------
TET_DATE = date(2026, 2, 17)     # Mùng 1 Tết Bính Ngọ
# Ngày nghỉ (không phát sinh chứng từ)
HOLIDAYS = {
    # 2025
    date(2025, 1, 1),
    *[date(2025, 1, d) for d in range(25, 32)],   # nghỉ Tết Ất Tỵ 2025
    *[date(2025, 2, d) for d in range(1, 3)],
    date(2025, 4, 7),                            # Giỗ Tổ 2025
    date(2025, 4, 30), date(2025, 5, 1),
    date(2025, 9, 1), date(2025, 9, 2),
    # 2026
    date(2026, 1, 1),
    *[date(2026, 2, d) for d in range(14, 23)],   # nghỉ Tết Bính Ngọ 2026
    date(2026, 4, 26),                           # Giỗ Tổ 2026
    date(2026, 4, 30), date(2026, 5, 1),
    date(2026, 9, 1), date(2026, 9, 2),
}
SATURDAY_FACTOR = 0.5            # thứ 7 làm nửa ngày
# Chủ nhật: chỉ khách lẻ mua tại showroom

# --- Khách hàng -----------------------------------------------------------
# customer_type trong catalog: Retail / Dealer / Distributor / Project / Business
CUSTOMER_MIX = {
    "Dealer": 650,
    "Distributor": 35,
    "Project / Business": 90,
    "Retail": 2800,
}
CUSTOMER_PREFIX = {"Retail": "RE", "Dealer": "DE", "Distributor": "DI", "Project / Business": "PR"}

# Sức mua mỗi tháng (VND, trước VAT): trung vị và độ phân tán lognormal.
# Doanh thu năm mục tiêu ≈ 200 tỷ: đại lý ~55%, NPP ~30%, dự án ~12%, khách lẻ ~3%.
# Độ phân tán (sigma) lấy từ hồ sơ hành vi công ty B2B thật: top 1% khách chiếm ~61% doanh thu, top 20% ~96%.
# Trung vị đã hạ để tổng doanh thu giữ nguyên (trung bình lognormal = trung vị × e^(sigma²/2)).
MONTHLY_BUDGET = {
    "Dealer": (1_000_000, 2.5),
    "Distributor": (66_000_000, 1.7),
}
# Khoảng cách giữa hai đơn của cùng một khách (ngày): khách lớn mua dày, khách nhỏ thưa.
ORDER_INTERVAL_DAYS = {"Dealer": (3, 75), "Distributor": (4, 20)}
# --- Hành vi mua học từ hồ sơ công ty B2B thật (build_profile.py, đo bằng compare_profile.py) ----------
GAP_SIGMA = 0.8                   # khoảng cách giữa hai đơn lệch phải: nhiều đơn dồn dập, thỉnh thoảng nghỉ lâu
ORDER_VALUE_SIGMA = 1.3           # giá trị mỗi đơn dao động quanh sức mua của khách (đã bù để giữ trung bình)
ONE_OFF_DEALER_SHARE = 0.45       # khách chỉ mua đúng 1 đơn rồi không quay lại (thật: ~40% khách chỉ có 1 đơn)
# Số dòng mỗi đơn (đại lý, NPP); khoá 20 = "20 dòng trở lên".
LINES_PER_ORDER_SHARE = {1: 0.546, 2: 0.194, 3: 0.088, 4: 0.051, 5: 0.033, 6: 0.023, 7: 0.014, 8: 0.010,
                         9: 0.008, 10: 0.006, 12: 0.006, 15: 0.005, 20: 0.016}
B2B_QUOTE_SHARE = 0.5             # ~50% đơn có báo giá trước
# Độ trễ báo giá → đơn (ngày): trung vị 0, p75 5, p90 23. (khoảng ngày, xác suất)
QUOTE_LEAD_BUCKETS = [((0, 0), 0.57), ((1, 5), 0.21), ((6, 23), 0.13), ((24, 60), 0.09)]
# Báo giá được duyệt nhưng khách không đặt (thật: chỉ ~64% báo giá duyệt thành đơn → 0.56 báo giá hụt trên mỗi đơn có báo giá)
LOST_QUOTES_PER_QUOTED_ORDER = {"Dealer": 0.6, "Distributor": 0.4}
# Dòng báo giá đã duyệt mà quá ngần ấy ngày vẫn chưa thành đơn thì tự chuyển WIN/PENDING → LOST
QUOTE_LINE_LOST_AFTER_DAYS = 60
SATURDAY_ORDER_KEEP = 0.45        # đơn B2B rơi vào thứ 7 chỉ giữ ~45%, còn lại dời sang thứ 2 (thật: 0.08 vs 0.18)

PROJECT_ORDERS_PER_YEAR = (1, 4)
PROJECT_ORDER_VALUE = (125_000_000, 0.8)      # trung vị, sigma
RETAIL_ORDERS_PER_DAY = 2.2

# Tỷ trọng doanh thu theo ngành hàng (dùng để chọn ngành khi lên đơn)
CATEGORY_SHARE = {
    "Điều hòa": 22, "Tủ lạnh": 16, "Máy giặt": 13, "Tủ đông - Tủ mát": 4, "Máy nước nóng": 5,
    "Máy sấy quần áo": 2, "Máy lọc nước": 5, "Máy lọc không khí": 3, "Quạt điện": 4,
    "Quạt điều hòa": 1.5, "Quạt sưởi": 1.5, "Máy hút ẩm": 0.6, "Máy hút bụi": 1.6, "Robot hút bụi": 1.6,
    "Nồi cơm điện": 3, "Nồi chiên không dầu": 2.5, "Lò vi sóng": 1.5, "Bếp từ": 3, "Bếp hồng ngoại": 0.8,
    "Bếp ga": 1, "Máy hút mùi": 1.5, "Máy rửa chén": 1.2, "Bình đun siêu tốc": 0.6, "Máy xay sinh tố": 1,
    "Máy xay thịt": 0.3, "Nồi áp suất": 0.8, "Lò nướng": 0.6, "Máy ép trái cây": 0.6, "Bàn ủi": 0.5,
}
# Khách dự án (khách sạn, chung cư, trường học) chỉ mua một số ngành
PROJECT_CATEGORIES = {"Điều hòa": 5, "Máy nước nóng": 3, "Tủ lạnh": 2, "Máy giặt": 1, "Tủ đông - Tủ mát": 1,
                      "Máy lọc nước": 2, "Bếp từ": 1, "Máy hút mùi": 1, "Quạt điện": 1}

# Kho đặt tại Hà Nội nên khách tập trung miền Bắc
REGION_WEIGHT = {"Bắc": 0.58, "Trung": 0.25, "Nam": 0.17}

# Chiết khấu trên giá niêm yết (gross_price) theo loại khách: (min, max) %
DISCOUNT_RANGE = {
    "Distributor": (18, 24),
    "Dealer": (10, 16),
    "Project / Business": (8, 15),
    "Retail": (0, 5),
}
PAYMENT_TERMS_DAYS = {"Distributor": 45, "Dealer": 30, "Project / Business": 60, "Retail": 0}
# Hạn mức công nợ (VND)
CREDIT_LIMIT = {
    "Distributor": (3_000_000_000, 8_000_000_000),
    "Dealer": (300_000_000, 1_500_000_000),
    "Project / Business": (500_000_000, 3_000_000_000),
    "Retail": (0, 0),
}
# Tỷ lệ khách trả chậm hơn hạn (tạo nợ quá hạn thực tế)
LATE_PAYER_RATIO = 0.12

# --- Thuế ------------------------------------------------------------------
# Giảm thuế GTGT còn 8% đến hết 31/12/2026 (NQ 204/2025/QH15).
# Điều hòa ≤ 90.000 BTU chịu thuế TTĐB nên không được giảm, giữ 10%.
VAT_DEFAULT = 8
VAT_BY_CATEGORY = {"Điều hòa": 10}

# --- Giá vốn ---------------------------------------------------------------
# Giá mua từ hãng = giá niêm yết × hệ số (hãng chiết khấu cho nhà phân phối)
COST_RATIO_RANGE = (0.68, 0.78)
USD_VND = {  # tỷ giá bán USD tham khảo theo tháng (VCB), dùng cho PO nhập khẩu
    # 2024
    (2024, 10): 25_100, (2024, 11): 25_150, (2024, 12): 25_200,
    # 2025
    (2025, 1): 25_300, (2025, 2): 25_350, (2025, 3): 25_400,
    (2025, 4): 25_450, (2025, 5): 25_500, (2025, 6): 25_600,
    (2025, 7): 25_800, (2025, 8): 26_100, (2025, 9): 26_200,
    (2025, 10): 26_350, (2025, 11): 26_390, (2025, 12): 26_420,
    # 2026
    (2026, 1): 26_300, (2026, 2): 26_250, (2026, 3): 26_280,
    (2026, 4): 26_330, (2026, 5): 26_360, (2026, 6): 26_400,
    (2026, 7): 26_420, (2026, 8): 26_380, (2026, 9): 26_350,
}

# --- Mùa vụ ---------------------------------------------------------------
# Hệ số theo tháng (1..12) cho lượng hàng đại lý nhập về (sell-in đi trước
# mùa bán lẻ khoảng 1 tháng).
_FLAT = [1.0] * 12
_SUMMER = [0.6, 0.7, 1.6, 2.1, 2.0, 1.6, 1.1, 0.7, 0.5, 0.4, 0.4, 0.5]
_WINTER = [1.6, 0.8, 0.5, 0.3, 0.3, 0.3, 0.3, 0.3, 0.6, 1.0, 1.8, 2.0]
_TET = [1.7, 0.6, 0.8, 0.9, 0.9, 0.9, 0.9, 0.9, 1.0, 1.0, 1.2, 1.5]
_HUMID = [0.9, 1.6, 2.0, 1.4, 0.8, 0.7, 0.7, 0.7, 0.8, 0.8, 0.9, 0.9]   # nồm miền Bắc
_AIR = [1.5, 1.0, 0.8, 0.7, 0.6, 0.6, 0.6, 0.6, 0.8, 1.2, 1.5, 1.6]     # ô nhiễm mùa đông

SEASONALITY = {
    "Điều hòa": _SUMMER,
    "Quạt điện": _SUMMER,
    "Quạt điều hòa": _SUMMER,
    "Tủ đông - Tủ mát": [0.8, 0.6, 1.1, 1.4, 1.5, 1.4, 1.1, 0.9, 0.8, 0.8, 0.8, 1.1],
    "Tủ lạnh": [1.4, 0.6, 1.0, 1.2, 1.2, 1.1, 1.0, 0.9, 0.9, 0.9, 1.0, 1.3],
    "Máy nước nóng": _WINTER,
    "Quạt sưởi": [1.5, 0.5, 0.1, 0.05, 0.05, 0.05, 0.05, 0.05, 0.3, 1.0, 2.2, 2.5],
    "Máy sấy quần áo": _HUMID,
    "Máy hút ẩm": _HUMID,
    "Máy lọc không khí": _AIR,
    "Máy giặt": [1.3, 0.8, 1.1, 1.0, 1.0, 0.9, 0.9, 0.9, 0.9, 1.0, 1.0, 1.2],
}
DEFAULT_SEASONALITY = _TET          # đồ gia dụng nhỏ: cao điểm mua sắm Tết

# Ngành hàng gần như không bán ở miền Nam / Trung
REGION_CATEGORY_FACTOR = {
    "Quạt sưởi": {"Bắc": 1.0, "Trung": 0.3, "Nam": 0.0},
    "Máy nước nóng": {"Bắc": 1.0, "Trung": 0.6, "Nam": 0.3},
    "Máy hút ẩm": {"Bắc": 1.0, "Trung": 0.3, "Nam": 0.1},
    "Máy sấy quần áo": {"Bắc": 1.0, "Trung": 0.6, "Nam": 0.5},
    "Máy lọc không khí": {"Bắc": 1.0, "Trung": 0.6, "Nam": 0.8},
}

# Dịp khuyến mãi bán lẻ làm tăng đơn khách lẻ trong khoảng ngày
RETAIL_EVENTS = [
    # 2024
    (date(2024, 11, 9), date(2024, 11, 12), 1.8),    # 11.11
    (date(2024, 11, 26), date(2024, 11, 30), 1.6),   # Black Friday
    (date(2024, 12, 10), date(2024, 12, 13), 1.5),   # 12.12
    (date(2025, 6, 4), date(2025, 6, 7), 1.4),       # 6.6
    # 2025-2026
    (date(2025, 11, 9), date(2025, 11, 12), 1.8),    # 11.11
    (date(2025, 11, 26), date(2025, 11, 30), 1.6),   # Black Friday
    (date(2025, 12, 10), date(2025, 12, 13), 1.5),   # 12.12
    (date(2026, 6, 4), date(2026, 6, 7), 1.4),       # 6.6
]

# --- Mua hàng -------------------------------------------------------------
REVIEW_WEEKDAY = 0           # thứ 2 hằng tuần phòng mua rà soát tồn kho
SAFETY_DAYS = 7              # tồn an toàn ≈ 7 ngày bán
ORDER_COVER_DAYS = {"domestic": 7, "import": 20}   # mỗi lần đặt hàng đủ bán bao nhiêu ngày
SUPPLIER_LATE_RATIO = {"domestic": 0.08, "import": 0.20}
