---
title: Chính sách chiết khấu thương mại và bảo vệ biên lợi nhuận
group: policy
audience: nhân viên kinh doanh, trưởng phòng kinh doanh, kế toán
status: draft
source: Dự thảo nội bộ dựa trên quy tắc định giá trong hệ thống Smart ERP
verified_by: null
verified_at: null
---

# Chính sách chiết khấu thương mại và bảo vệ biên lợi nhuận

## Phân hạng khách hàng và chiết khấu cơ bản

Chính sách chiết khấu áp dụng trên giá niêm yết (chưa VAT) theo từng nhóm đối tác B2B:

| Phân hạng khách hàng | Mã nhận diện | Chiết khấu cơ bản | Điều kiện thưởng số lượng (+2%) |
|---|---|---:|---|
| Nhà phân phối (`Distributor`) | `DI-*` | 18% | Từ 20 sản phẩm/dòng trở lên |
| Đại lý (`Dealer`) | `DE-*` | 12% | Từ 10 sản phẩm/dòng trở lên |
| Khách dự án (`Project / Business`) | `PR-*` | 10% | Từ 15 sản phẩm/dòng trở lên |
| Khách lẻ (`Retail`) | `RE-*` | 0% | Từ 5 sản phẩm/dòng trở lên |

## Thuế GTGT (VAT)

- Mức thuế GTGT tiêu chuẩn áp dụng cho ngành hàng điện máy, thiết bị gia dụng là **8%** (trừ các nhóm hàng có quy định thuế suất riêng theo nghị định hiện hành).

## Sàn biên lợi nhuận gộp và phê duyệt ngoại lệ

- **Mức an toàn (`AN_TOAN`)**: Biên lợi nhuận gộp từ **5,0%** trở lên. Nhân viên kinh doanh được phép lập báo giá và đơn bán theo quy trình chuẩn.
- **Cảnh báo biên thấp (`CANH_BAO_BIEN_THAP`)**: Biên lợi nhuận gộp dưới **5,0%** nhưng đơn giá bán vẫn lớn hơn hoặc bằng giá vốn. Bắt buộc có phê duyệt ngoại lệ của **Trưởng phòng Kinh doanh (`SALE_MANAGER`)**.
- **Bán dưới giá vốn (`LO_VON`)**: Đơn giá bán sau chiết khấu thấp hơn giá vốn nhập kho. Hệ thống cảnh báo đỏ và chỉ được thực hiện trong chương trình xả hàng tồn chết có phê duyệt của **Ban Giám đốc (`SUPER_ADMIN`)**.
