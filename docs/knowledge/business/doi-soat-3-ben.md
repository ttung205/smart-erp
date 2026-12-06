---
title: Quy trình đối soát 3 bên (3-Way Matching) trong mua hàng
group: business
audience: nhân viên mua hàng, kho vận, kế toán công nợ
status: draft
source: Quy trình mua hàng và nhập kho Smart ERP (purchase-service, inventory-service, finance-service)
verified_by: null
verified_at: null
---

# Quy trình đối soát 3 bên (3-Way Matching) trong mua hàng

## Mục đích

Đối soát 3 bên đảm bảo công ty chỉ thanh toán đúng số lượng hàng thực tế đã nhập kho theo đúng đơn giá đã thỏa thuận trên Đơn mua hàng, ngăn ngừa sai lệch số lượng, trùng hóa đơn và tăng giá bất thường.

## Ba chứng từ đối chiếu

1. **Đơn mua hàng (PO — `purchase-service`)**: Xác nhận nhà cung cấp, danh sách Internal Code, số lượng đặt mua (`qty_ordered`), đơn giá cam kết (`unit_cost`) và ngày giao dự kiến.
2. **Phiếu nhập kho (GRN — `purchase-service` & `inventory-service`)**: Xác nhận số lượng thực nhận vào kho (`qty_received`) và ghi tăng sổ cái tồn thực tế (`PURCHASE_RECEIPT` / `GOODS_RECEIPT`).
3. **Hóa đơn mua hàng (VAT Invoice)**: Xác nhận giá trị thanh toán nhà cung cấp yêu cầu.

## Xử lý khi phát hiện sai lệch

- **Nhận thiếu so với PO (`qty_received < qty_ordered`)**: Trạng thái PO giữ ở `PartiallyReceived`, bộ phận mua hàng đôn đốc phần giao bổ sung hoặc chốt đóng PO theo số thực nhận.
- **Nhận vượt PO (`qty_received > qty_ordered`)**: Kho không tự nhập vượt khi chưa có điều chỉnh PO được Trưởng phòng mua hàng phê duyệt.
- **Lệch đơn giá so với lịch sử/PO**: Kiểm tra bằng công cụ cảnh báo biến động giá mua (`purchase_price_variance_alert`); mọi mức tăng vượt ngưỡng **5%** phải có giải trình từ nhà cung cấp trước khi duyệt thanh toán.
