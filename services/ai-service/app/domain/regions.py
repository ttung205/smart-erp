"""Phân vùng địa lý tỉnh/thành, dùng để gắn vùng cho khách hàng trong kho phân tích và trong bộ mô phỏng."""

# Phân vùng 34 tỉnh/thành sau sáp nhập (theo tên trong dữ liệu hành chính 2025)
REGION_OF = {
    "Thành phố Hà Nội": "Bắc", "Tỉnh Cao Bằng": "Bắc", "Tỉnh Tuyên Quang": "Bắc", "Tỉnh Điện Biên": "Bắc",
    "Tỉnh Lai Châu": "Bắc", "Tỉnh Sơn La": "Bắc", "Tỉnh Lào Cai": "Bắc", "Tỉnh Thái Nguyên": "Bắc",
    "Tỉnh Lạng Sơn": "Bắc", "Tỉnh Quảng Ninh": "Bắc", "Tỉnh Bắc Ninh": "Bắc", "Tỉnh Phú Thọ": "Bắc",
    "Thành phố Hải Phòng": "Bắc", "Tỉnh Hưng Yên": "Bắc", "Tỉnh Ninh Bình": "Bắc",
    "Tỉnh Thanh Hóa": "Trung", "Tỉnh Nghệ An": "Trung", "Tỉnh Hà Tĩnh": "Trung", "Tỉnh Quảng Trị": "Trung",
    "Thành phố Huế": "Trung", "Thành phố Đà Nẵng": "Trung", "Tỉnh Quảng Ngãi": "Trung", "Tỉnh Gia Lai": "Trung",
    "Tỉnh Khánh Hòa": "Trung", "Tỉnh Đắk Lắk": "Trung", "Tỉnh Lâm Đồng": "Trung",
    "Tỉnh Đồng Nai": "Nam", "Thành phố Hồ Chí Minh": "Nam", "Tỉnh Tây Ninh": "Nam", "Tỉnh Đồng Tháp": "Nam",
    "Tỉnh Vĩnh Long": "Nam", "Tỉnh An Giang": "Nam", "Thành phố Cần Thơ": "Nam", "Tỉnh Cà Mau": "Nam",
}
