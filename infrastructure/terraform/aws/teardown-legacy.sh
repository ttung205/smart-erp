#!/usr/bin/env bash
# XÓA MỘT LẦN các tài nguyên tốn tiền đã dựng TAY trước khi có Terraform, để chi phí về 0 khi tạm ngưng dự án.
# Dữ liệu (RDS, Mongo trên máy A, tệp EFS, bản sao lưu S3) bị xóa vĩnh viễn: chỉ là dữ liệu mẫu, dựng lại sẽ migrate và seed.
# Sau lần này, tắt/bật bằng down.sh / up.sh (Terraform).
#
# Chạy trong AWS CloudShell bằng quyền quản trị, ở thư mục chứa script:
#   ALERT_EMAIL=ban@example.com bash teardown-legacy.sh     # ALERT_EMAIL (tùy chọn): tạo Zero-Spend Budget báo qua email
# Chạy lại an toàn: bước nào đã xong thì bỏ qua.
#
# GIỮ LẠI (miễn phí): VPC, subnet, security group, DB subnet group, IAM, chứng chỉ ACM, bucket S3 (rỗng), SSM image-tag.
set -uo pipefail
R="--region ${REGION:-ap-southeast-1}"
SSM_PREFIX=/smart-erp/prod
SECRETS_DIR="$HOME/smart-erp-secrets"
ASG=erp-app-asg
LT=erp-app-lt
INSTANCES="i-0f3373bf8da54d26e i-02f659cc81b30b495"   # smart-erp-app-a, smart-erp-app-b
AMI=ami-0c3c5b6741de3c317
DB=smart-erp-db
EFS_IDS="${EFS_IDS:-fs-0d08f996b0e9f86e4}"
BUCKET=smart-erp-backup

log() { echo; echo "== $*"; }
warn() { echo "   ! $*"; }

echo "Script sẽ XÓA VĨNH VIỄN: ASG $ASG, launch template $LT, EC2 $INSTANCES (và ổ EBS), AMI $AMI,"
echo "RDS $DB cùng mọi snapshot, EFS $EFS_IDS, mọi object trong s3://$BUCKET, tham số SSM $SSM_PREFIX/env-app"
echo "(được lưu ra $SECRETS_DIR trước), log group RDSOSMetrics, alarm của ASG."
read -rp "Gõ XOA để tiếp tục: " ok
[ "$ok" = XOA ] || { echo "Hủy."; exit 1; }

log "1. Lưu .env của tầng ứng dụng (SSM env-app) ra $SECRETS_DIR: up.sh cần file này để dựng lại"
mkdir -p "$SECRETS_DIR"; chmod 700 "$SECRETS_DIR"
if aws ssm get-parameter $R --name "$SSM_PREFIX/env-app" --with-decryption --query Parameter.Value --output text > "$SECRETS_DIR/env-app.tmp" 2> /dev/null; then
  mv "$SECRETS_DIR/env-app.tmp" "$SECRETS_DIR/env-app"; chmod 600 "$SECRETS_DIR/env-app"
  echo "   đã lưu $(wc -l < "$SECRETS_DIR/env-app") dòng"
else
  rm -f "$SECRETS_DIR/env-app.tmp"
  [ -s "$SECRETS_DIR/env-app" ] && echo "   tham số không còn, đã có bản lưu từ lần trước" \
    || { echo "LỖI: không đọc được $SSM_PREFIX/env-app và chưa có bản lưu. Dừng để không mất .env."; exit 1; }
fi
grep -q '^MYSQL_ROOT_PASSWORD=' "$SECRETS_DIR/env-app" || { echo "LỖI: bản lưu thiếu MYSQL_ROOT_PASSWORD"; exit 1; }

log "2. Xóa ASG (kèm scaling policy và 2 CloudWatch alarm), rồi launch template"
if aws autoscaling describe-auto-scaling-groups $R --auto-scaling-group-names $ASG --query 'AutoScalingGroups[0].AutoScalingGroupName' --output text | grep -q $ASG; then
  aws autoscaling delete-auto-scaling-group $R --auto-scaling-group-name $ASG --force-delete
  echo "   chờ ASG xóa xong..."
  while aws autoscaling describe-auto-scaling-groups $R --auto-scaling-group-names $ASG --query 'AutoScalingGroups[0].AutoScalingGroupName' --output text | grep -q $ASG; do sleep 10; done
fi
aws ec2 delete-launch-template $R --launch-template-name $LT > /dev/null 2>&1 && echo "   đã xóa $LT" || echo "   $LT không còn"
alarms=$(aws cloudwatch describe-alarms $R --alarm-name-prefix "TargetTracking-$ASG" --query 'MetricAlarms[].AlarmName' --output text)
[ -n "$alarms" ] && aws cloudwatch delete-alarms $R --alarm-names $alarms

log "3. Terminate EC2 (máy A, máy B) và xóa ổ EBS còn sót"
existing=$(aws ec2 describe-instances $R --instance-ids $INSTANCES --filters Name=instance-state-name,Values=pending,running,stopping,stopped \
  --query 'Reservations[].Instances[].InstanceId' --output text 2> /dev/null)
vols=$(aws ec2 describe-volumes $R --filters Name=attachment.instance-id,Values=${INSTANCES// /,} --query 'Volumes[].VolumeId' --output text)
if [ -n "$existing" ]; then
  aws ec2 terminate-instances $R --instance-ids $existing > /dev/null
  aws ec2 wait instance-terminated $R --instance-ids $existing
  echo "   đã terminate $existing"
fi
for v in $vols; do
  state=$(aws ec2 describe-volumes $R --volume-ids "$v" --query 'Volumes[0].State' --output text 2> /dev/null) || continue
  [ "$state" = available ] && aws ec2 delete-volume $R --volume-id "$v" && echo "   đã xóa ổ $v"
done

log "4. Gỡ AMI và snapshot của nó"
snaps=$(aws ec2 describe-images $R --image-ids $AMI --query 'Images[0].BlockDeviceMappings[].Ebs.SnapshotId' --output text 2> /dev/null)
if [ -n "$snaps" ] && [ "$snaps" != None ]; then
  aws ec2 deregister-image $R --image-id $AMI && echo "   đã gỡ $AMI"
  for s in $snaps; do aws ec2 delete-snapshot $R --snapshot-id "$s" && echo "   đã xóa $s"; done
fi
# Snapshot mồ côi của AMI đã gỡ trước đó
for s in $(aws ec2 describe-snapshots $R --owner-ids self --query 'Snapshots[?contains(Description,`CreateImage`)].SnapshotId' --output text); do
  aws ec2 delete-snapshot $R --snapshot-id "$s" 2> /dev/null && echo "   đã xóa snapshot mồ côi $s"
done

log "5. Xóa RDS $DB (không giữ final snapshot, xóa luôn automated backup) và snapshot thủ công"
kms=$(aws rds describe-db-instances $R --db-instance-identifier $DB --query 'DBInstances[0].KmsKeyId' --output text 2> /dev/null)
status=$(aws rds describe-db-instances $R --db-instance-identifier $DB --query 'DBInstances[0].DBInstanceStatus' --output text 2> /dev/null)
if [ -n "$status" ]; then
  # RDS đang starting/stopping thì không xóa được: chờ ổn định
  while [[ "$status" =~ ^(starting|stopping|backing-up|modifying|rebooting|configuring-enhanced-monitoring)$ ]]; do
    echo "   RDS đang $status, chờ..."; sleep 30
    status=$(aws rds describe-db-instances $R --db-instance-identifier $DB --query 'DBInstances[0].DBInstanceStatus' --output text)
  done
  if [ "$status" != deleting ]; then
    aws rds modify-db-instance $R --db-instance-identifier $DB --no-deletion-protection --apply-immediately > /dev/null 2>&1
    aws rds delete-db-instance $R --db-instance-identifier $DB --skip-final-snapshot --delete-automated-backups > /dev/null
  fi
  echo "   chờ RDS xóa xong (5-15 phút)..."
  aws rds wait db-instance-deleted $R --db-instance-identifier $DB
fi
for s in $(aws rds describe-db-snapshots $R --snapshot-type manual --query 'DBSnapshots[].DBSnapshotIdentifier' --output text); do
  aws rds delete-db-snapshot $R --db-snapshot-identifier "$s" > /dev/null && echo "   đã xóa snapshot $s"
done
for a in $(aws rds describe-db-instance-automated-backups $R --query 'DBInstanceAutomatedBackups[].DbiResourceId' --output text); do
  aws rds delete-db-instance-automated-backup $R --dbi-resource-id "$a" > /dev/null && echo "   đã xóa automated backup $a"
done
if [ -n "$kms" ] && [ "$kms" != None ]; then
  manager=$(aws kms describe-key $R --key-id "$kms" --query 'KeyMetadata.KeyManager' --output text 2> /dev/null)
  if [ "$manager" = CUSTOMER ]; then
    warn "RDS dùng KMS key tự tạo ($kms, 1 USD/tháng): lên lịch xóa sau 7 ngày"
    aws kms schedule-key-deletion $R --key-id "$kms" --pending-window-in-days 7 > /dev/null
  fi
fi

log "6. Xóa EFS $EFS_IDS (mount target trước)"
for fs in $EFS_IDS; do
  aws efs describe-file-systems $R --file-system-id "$fs" > /dev/null 2>&1 || { echo "   $fs không còn"; continue; }
  for mt in $(aws efs describe-mount-targets $R --file-system-id "$fs" --query 'MountTargets[].MountTargetId' --output text); do
    aws efs delete-mount-target $R --mount-target-id "$mt"
  done
  while [ "$(aws efs describe-mount-targets $R --file-system-id "$fs" --query 'length(MountTargets)' --output text)" != 0 ]; do sleep 10; done
  aws efs delete-file-system $R --file-system-id "$fs" && echo "   đã xóa $fs"
done

log "7. Xóa recovery point của AWS Backup thuộc EFS/RDS cũ"
for v in $(aws backup list-backup-vaults $R --query 'BackupVaultList[].BackupVaultName' --output text 2> /dev/null); do
  for rp in $(aws backup list-recovery-points-by-backup-vault $R --backup-vault-name "$v" \
      --query 'RecoveryPoints[?contains(ResourceArn,`elasticfilesystem`)||contains(ResourceArn,`smart-erp`)].RecoveryPointArn' --output text); do
    aws backup delete-recovery-point $R --backup-vault-name "$v" --recovery-point-arn "$rp" && echo "   đã xóa $rp"
  done
done

log "8. Làm rỗng s3://$BUCKET (mọi phiên bản object; giữ bucket và cấu hình, bucket rỗng miễn phí)"
python3 - "$BUCKET" << 'PY'
import sys, boto3, botocore
b = boto3.resource("s3").Bucket(sys.argv[1])
try:
    b.object_versions.delete()
    b.objects.all().delete()
    print("   đã làm rỗng")
except botocore.exceptions.ClientError as e:
    print("   bỏ qua:", e.response["Error"]["Code"])
PY

log "9. Xóa tham số SSM env-app (tier Advanced, có phí). Giữ image-tag (Standard, miễn phí)"
aws ssm delete-parameter $R --name "$SSM_PREFIX/env-app" 2> /dev/null && echo "   đã xóa" || echo "   không còn"

log "10. Xóa log group RDSOSMetrics (Enhanced Monitoring) và Elastic IP chưa gắn"
aws logs delete-log-group $R --log-group-name RDSOSMetrics 2> /dev/null && echo "   đã xóa RDSOSMetrics"
for e in $(aws ec2 describe-addresses $R --query 'Addresses[?AssociationId==null].AllocationId' --output text); do
  aws ec2 release-address $R --allocation-id "$e" && echo "   đã nhả $e"
done

if [ -n "${ALERT_EMAIL:-}" ]; then
  log "11. Zero-Spend Budget: email tới $ALERT_EMAIL khi chi phí vượt 0,01 USD"
  acct=$(aws sts get-caller-identity --query Account --output text)
  aws budgets create-budget --account-id "$acct" \
    --budget '{"BudgetName":"zero-spend","BudgetLimit":{"Amount":"0.01","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST"}' \
    --notifications-with-subscribers "[{\"Notification\":{\"NotificationType\":\"ACTUAL\",\"ComparisonOperator\":\"GREATER_THAN\",\"Threshold\":100,\"ThresholdType\":\"PERCENTAGE\"},\"Subscribers\":[{\"SubscriptionType\":\"EMAIL\",\"Address\":\"$ALERT_EMAIL\"}]}]" \
    2> /dev/null && echo "   đã tạo" || echo "   đã có budget zero-spend (hoặc lỗi quyền)"
fi

echo
echo "XONG. Việc còn lại:"
echo "  1. TẢI VỀ máy bạn file $SECRETS_DIR/env-app (CloudShell: Actions -> Download file). CloudShell xóa thư mục home"
echo "     nếu 120 ngày không dùng; mất file này thì phải sinh lại toàn bộ secret bằng scripts/aws/make-prod-env.ps1 -Ha."
echo "  2. Chạy lại: bash inventory.sh  (mọi mục tốn tiền phải trống)"
