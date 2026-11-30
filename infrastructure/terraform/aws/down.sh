#!/usr/bin/env bash
# Tắt toàn bộ Smart ERP trên AWS để chi phí về 0: terraform destroy, rồi gỡ tham số SSM env-app (tier Advanced có phí).
# Dữ liệu (RDS, Mongo, EFS) bị xóa: chỉ là dữ liệu mẫu, up.sh sẽ migrate và seed lại. Chạy trong CloudShell:
#   bash down.sh
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/bin:$PATH"
REGION=${REGION:-ap-southeast-1}
SECRETS_DIR="$HOME/smart-erp-secrets"

echo "== Lưu lại .env từ SSM ra $SECRETS_DIR/env-app (phòng khi đã sửa trên SSM)"
mkdir -p "$SECRETS_DIR"; chmod 700 "$SECRETS_DIR"
aws ssm get-parameter --region "$REGION" --name /smart-erp/prod/env-app --with-decryption \
  --query Parameter.Value --output text > "$SECRETS_DIR/env-app.tmp"
mv "$SECRETS_DIR/env-app.tmp" "$SECRETS_DIR/env-app"; chmod 600 "$SECRETS_DIR/env-app"

echo "== terraform destroy (cần tham số env-app còn tồn tại nên gỡ nó SAU bước này)"
terraform init -input=false > /dev/null
terraform destroy "$@"

echo "== Gỡ tham số SSM env-app và log group còn sót"
aws ssm delete-parameter --region "$REGION" --name /smart-erp/prod/env-app
aws logs delete-log-group --region "$REGION" --log-group-name RDSOSMetrics 2> /dev/null || true

echo "XONG. Kiểm tra: bash inventory.sh (mọi mục tốn tiền phải trống). Nhớ tải $SECRETS_DIR/env-app về máy bạn."
