# Smart ERP trên AWS bằng Terraform: tắt về 0 đồng, cần thì dựng lại

Terraform quản lý **mọi thứ tốn tiền**: RDS MySQL, EFS cùng mount target, máy A, launch template, ASG cùng scaling policy, hai ALB với 18 target group. Phần **miễn phí** vẫn để trên AWS và được tham chiếu qua biến ở đầu `main.tf`: VPC mặc định, subnet (kể cả `erp-private-*`), security group, DB subnet group, IAM role `ec2-ssm-smart-erp`, chứng chỉ ACM, bucket `smart-erp-backup` (rỗng), tham số SSM `image-tag`.

Dữ liệu chỉ là dữ liệu mẫu. Tắt là xóa hẳn, không giữ snapshot (snapshot vẫn bị tính tiền). Dựng lại thì có DB trống, máy A tự chạy `rds-init.sh`, migration và seed.

| File | Việc |
|---|---|
| `inventory.sh` | Liệt kê mọi thứ có thể tính tiền, chỉ đọc |
| `teardown-legacy.sh` | Chạy **một lần**: xóa các tài nguyên dựng tay trước khi có Terraform |
| `up.sh` | Đưa `.env` lên SSM rồi `terraform apply` |
| `down.sh` | `terraform destroy` rồi gỡ `.env` khỏi SSM |
| `user-data.sh.tftpl` | Script khởi động máy: Ubuntu gốc → Docker, EFS, mã nguồn, `.env`, deploy. Không còn golden AMI |

Chạy mọi thứ trong **AWS CloudShell** (region `ap-southeast-1`) bằng tài khoản quản trị. User `dev-local` không đủ quyền.

```bash
git clone https://github.com/ttung205/smart-erp.git && cd smart-erp/infrastructure/terraform/aws
```

## Lần đầu: dọn hệ thống dựng tay
```bash
bash inventory.sh | tee before.txt
ALERT_EMAIL=<email của bạn> bash teardown-legacy.sh    # gõ XOA để xác nhận; ALERT_EMAIL tạo Zero-Spend Budget
bash inventory.sh | tee after.txt                      # mọi mục tốn tiền phải trống
```
**Tải `~/smart-erp-secrets/env-app` về máy bạn** (Actions → Download file). Đây là `.env` thật của production và là thứ duy nhất cần giữ. CloudShell xóa thư mục home nếu 120 ngày không dùng.

## Dựng lại
1. Merge nhánh chứa thư mục này vào `main`. Máy mới clone nhánh `main`, và `scripts/aws/asg-boot.sh` cần bản đã sửa để nhận `INTERNAL_LB_HOST` mới.
2. Nếu home của CloudShell đã mất: Upload `env-app`, rồi chạy `mkdir -p ~/smart-erp-secrets && mv ~/env-app ~/smart-erp-secrets/`.
3. `bash up.sh`, gõ `yes`. Lần đầu sẽ cài Terraform vào `~/bin`. RDS mất 5–15 phút, máy A tự cài thêm khoảng 10 phút, máy ASG chờ máy A xong rồi mới deploy.
4. Ở pavietnam.vn, sửa CNAME `erp.transportbooking.xyz` sang output `alb_dns_name`.
5. Tạo Super Admin. `up.sh` in sẵn lệnh ở cuối.

Kiểm tra:
- `curl -s https://erp.transportbooking.xyz/ | grep -o 'assets/index-[^"]*\.js'`
- Log khởi động của máy A: `sudo tail -f /var/log/smart-erp-boot.log` (qua Session Manager).

Tùy chọn khi dựng: `bash up.sh -var asg_desired=0` (chỉ máy A, rẻ nhất), `-var db_multi_az=true` (giống cấu hình lúc bảo vệ, đắt gấp đôi phần DB).

Khác với hệ thống cũ:
- RDS mặc định Single-AZ và tắt Enhanced Monitoring.
- EFS tắt AWS Backup.
- ASG dùng health check EC2 với grace period 900 giây, vì dựng từ Ubuntu gốc chậm hơn golden AMI.
- Endpoint RDS **không đổi** (cùng identifier `smart-erp-db`), IP riêng của máy A được cố định ở `172.31.40.5`. Vì vậy `MYSQL_HOST` và `RABBITMQ_HOST` trong `env-app` vẫn đúng.
- `INTERNAL_LB_HOST` đổi theo ALB nội bộ mới, user data tự ghi đè giá trị này.

## Tắt
```bash
bash down.sh       # gõ yes
bash inventory.sh  # kiểm tra lại
```
`down.sh` cần `terraform.tfstate` do `up.sh` tạo trong thư mục này, nên **không xóa thư mục giữa hai lần**. Nếu lỡ mất state, chạy `teardown-legacy.sh` với `EFS_IDS=<id EFS mới>` (lấy id từ `inventory.sh`). State chứa mật khẩu quản trị RDS (đọc từ `env-app`), nên không commit nó; `.gitignore` đã chặn sẵn.

## Vì sao không chỉ "Stop"
- RDS dừng sẽ **tự bật lại sau 7 ngày**. Lần ngày 30/11/2026 nó tự chạy Multi-AZ nên vẫn tính tiền.
- Ổ EBS của máy đã dừng, snapshot AMI, snapshot RDS, tham số SSM tier Advanced, CloudWatch alarm và ALB đều tính tiền dù không có traffic.
