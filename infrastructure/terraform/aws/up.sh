#!/usr/bin/env bash
# Dựng lại toàn bộ Smart ERP trên AWS. Chạy trong AWS CloudShell (quyền quản trị), ở thư mục chứa script:
#   bash up.sh                 # mặc định: máy A + 1 máy ASG, RDS Single-AZ
#   bash up.sh -var asg_desired=0 -var db_multi_az=true    # tham số thêm truyền thẳng cho terraform apply
# Cần file ~/smart-erp-secrets/env-app (.env của tầng ứng dụng, do teardown-legacy.sh/down.sh lưu ra; tải lên CloudShell
# bằng Actions -> Upload file rồi chuyển vào thư mục đó nếu home đã bị xóa).
set -euo pipefail
cd "$(dirname "$0")"
REGION=${REGION:-ap-southeast-1}
ENV_FILE="$HOME/smart-erp-secrets/env-app"
TF_VERSION=1.9.8

[ -s "$ENV_FILE" ] || { echo "Thiếu $ENV_FILE (.env của tầng ứng dụng)."; exit 1; }
grep -q '^HA_ROLE=b' "$ENV_FILE" || { echo "$ENV_FILE không phải .env của máy ứng dụng (thiếu HA_ROLE=b)."; exit 1; }

if ! command -v terraform > /dev/null; then
  echo "== Cài Terraform $TF_VERSION vào ~/bin (home của CloudShell được giữ lại giữa các phiên)"
  mkdir -p "$HOME/bin"; tmp=$(mktemp -d)
  curl -fsSL "https://releases.hashicorp.com/terraform/${TF_VERSION}/terraform_${TF_VERSION}_linux_amd64.zip" -o "$tmp/tf.zip"
  unzip -q "$tmp/tf.zip" -d "$HOME/bin"; rm -rf "$tmp"
  export PATH="$HOME/bin:$PATH"
fi

echo "== Đưa .env lên SSM /smart-erp/prod/env-app (SecureString, tier Advanced vì file > 4 KB)"
aws ssm put-parameter --region "$REGION" --name /smart-erp/prod/env-app --type SecureString --tier Advanced \
  --value "file://$ENV_FILE" --overwrite > /dev/null

echo "== terraform apply (RDS mất 5-15 phút, máy A dựng sau RDS)"
terraform init -input=false > /dev/null
terraform apply "$@"

cat << EOF

== Đã tạo hạ tầng. Máy tự cài trong khoảng 10 phút nữa:
   máy A: tail -f /var/log/smart-erp-boot.log  (aws ssm start-session --target $(terraform output -raw machine_a_id))
Việc làm tay:
  1. pavietnam.vn: CNAME erp.transportbooking.xyz -> $(terraform output -raw alb_dns_name)
  2. DB mới chưa có tài khoản đăng nhập. Trên máy A (Session Manager, sudo -iu ubuntu, cd /opt/smart-erp):
     docker compose run --rm --no-deps -e IDENTITY_ADMIN_PASSWORD='<mật khẩu từ 14 ký tự>' identity-service \\
       php artisan identity:bootstrap-admin --email=<email> --name='<họ tên>'
Tắt lại khi không dùng: bash down.sh
EOF
