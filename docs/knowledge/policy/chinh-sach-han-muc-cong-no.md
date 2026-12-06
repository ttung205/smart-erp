---
title: Chính sách hạn mức công nợ và xử lý nợ quá hạn
group: policy
audience: nhân viên kinh doanh, trưởng phòng kinh doanh, kế toán, kế toán trưởng
status: draft
source: Dự thảo nội bộ dựa trên quy chế tín dụng Smart ERP
verified_by: null
verified_at: null
---

# Chính sách hạn mức công nợ và xử lý nợ quá hạn

## Nguyên tắc cấp hạn mức tín dụng

- Mỗi khách hàng đại lý / nhà phân phối / dự án được thiết lập **hạn mức công nợ (`credit_limit`)** riêng trong danh mục đối tác.
- Trước khi lập đơn bán hoặc xuất kho trả sau, hệ thống đối chiếu tổng dư nợ hiện tại cộng giá trị đơn mới với hạn mức tín dụng và kiểm tra các hóa đơn đã quá hạn thanh toán.

## Phân cấp xử lý công nợ quá hạn

| Mức độ quá hạn | Điều kiện kích hoạt | Biện pháp xử lý bắt buộc |
|---|---|---|
| Mức 1 — Nhắc nợ định kỳ | Quá hạn dưới 30 ngày và chưa vượt hạn mức | Kế toán gửi bảng đối chiếu công nợ qua email và gọi điện nhắc trước/sau hạn 3 ngày. |
| Mức 2 — Khóa hạn mức & COD | Quá hạn từ **30 đến 59 ngày** hoặc tổng nợ vượt **100% hạn mức** | Tạm chặn duyệt đơn bán trả sau; yêu cầu thanh toán tối thiểu 50% phần nợ quá hạn; đơn mới bắt buộc thanh toán ngay khi giao (COD). |
| Mức 3 — Thu hồi nợ pháp chế | Quá hạn từ **60 ngày trở lên** | Gửi công văn thông báo nợ quá hạn lần cuối; dừng xuất toàn bộ đơn hàng mới; chuyển hồ sơ sang Kế toán trưởng và Pháp chế xử lý nếu không thanh toán trong 7 ngày. |

## Thẩm quyền nới hạn mức tạm thời

- Nới hạn mức công nợ tạm thời cho đơn hàng dự án lớn cần đề xuất bằng văn bản qua E-Office và có phê duyệt của **Kế toán trưởng (`FINANCE_ACCOUNTING_MANAGER`)** hoặc **Ban Giám đốc**.
