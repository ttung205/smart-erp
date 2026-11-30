#!/usr/bin/env bash
# Liệt kê MỌI thứ có thể tính tiền trong tài khoản (CHỈ ĐỌC, không sửa gì). Chạy trong AWS CloudShell bằng quyền quản trị:
#   bash inventory.sh | tee inventory.txt
# Mục tiêu sau khi tạm ngưng: mọi mục dưới đây trống, trừ những mục ghi "(miễn phí)".
set -uo pipefail
R=${REGION:-ap-southeast-1}
q() { "$@" 2>&1 | sed 's/^/    /'; }
h() { echo; echo "== $*"; }

h "Chi phí tháng này theo dịch vụ (USD)"
start=$(date -u +%Y-%m-01); end=$(date -u -d tomorrow +%F)
q aws ce get-cost-and-usage --time-period Start=$start,End=$end --granularity MONTHLY --metrics UnblendedCost \
  --group-by Type=DIMENSION,Key=SERVICE \
  --query 'ResultsByTime[0].Groups[?to_number(Metrics.UnblendedCost.Amount)>`0.005`].[Keys[0],Metrics.UnblendedCost.Amount]' --output text
h "Chi phí 3 ngày gần nhất theo loại sử dụng (thứ đang chạy)"
q aws ce get-cost-and-usage --time-period Start=$(date -u -d '3 days ago' +%F),End=$end --granularity MONTHLY --metrics UnblendedCost \
  --group-by Type=DIMENSION,Key=USAGE_TYPE \
  --query 'ResultsByTime[0].Groups[?to_number(Metrics.UnblendedCost.Amount)>`0.005`].[Keys[0],Metrics.UnblendedCost.Amount]' --output text

h "EC2";               q aws ec2 describe-instances --region $R --filters Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].[InstanceId,State.Name,InstanceType,Tags[?Key==`Name`]|[0].Value]' --output text
h "EBS volume";        q aws ec2 describe-volumes --region $R --query 'Volumes[].[VolumeId,Size,State,Attachments[0].InstanceId]' --output text
h "EBS snapshot";      q aws ec2 describe-snapshots --owner-ids self --region $R --query 'Snapshots[].[SnapshotId,VolumeSize,Description]' --output text
h "AMI";               q aws ec2 describe-images --owners self --region $R --query 'Images[].[ImageId,Name]' --output text
h "Elastic IP";        q aws ec2 describe-addresses --region $R --query 'Addresses[].[PublicIp,AllocationId,InstanceId]' --output text
h "IP công khai đang gắn"; q aws ec2 describe-network-interfaces --region $R --query 'NetworkInterfaces[?Association.PublicIp].[NetworkInterfaceId,Association.PublicIp,Description]' --output text
h "NAT Gateway";       q aws ec2 describe-nat-gateways --region $R --filter Name=state,Values=pending,available --query 'NatGateways[].NatGatewayId' --output text
h "VPC endpoint";      q aws ec2 describe-vpc-endpoints --region $R --query 'VpcEndpoints[].[VpcEndpointId,VpcEndpointType,ServiceName]' --output text
h "Load balancer";     q aws elbv2 describe-load-balancers --region $R --query 'LoadBalancers[].[LoadBalancerName,State.Code]' --output text
h "Target group (miễn phí)"; q aws elbv2 describe-target-groups --region $R --query 'TargetGroups[].TargetGroupName' --output text
h "ASG";               q aws autoscaling describe-auto-scaling-groups --region $R --query 'AutoScalingGroups[].[AutoScalingGroupName,MinSize,DesiredCapacity,MaxSize]' --output text
h "Launch template (miễn phí)"; q aws ec2 describe-launch-templates --region $R --query 'LaunchTemplates[].LaunchTemplateName' --output text
h "RDS instance";      q aws rds describe-db-instances --region $R --query 'DBInstances[].[DBInstanceIdentifier,DBInstanceStatus,DBInstanceClass,MultiAZ]' --output text
h "RDS snapshot";      q aws rds describe-db-snapshots --region $R --query 'DBSnapshots[].[DBSnapshotIdentifier,SnapshotType]' --output text
h "RDS automated backup còn giữ"; q aws rds describe-db-instance-automated-backups --region $R --query 'DBInstanceAutomatedBackups[].[DBInstanceIdentifier,Status]' --output text
h "EFS";               q aws efs describe-file-systems --region $R --query 'FileSystems[].[FileSystemId,Name,SizeInBytes.Value,LifeCycleState]' --output text
h "AWS Backup recovery point"
for v in $(aws backup list-backup-vaults --region $R --query 'BackupVaultList[].BackupVaultName' --output text 2>/dev/null); do
  echo "    vault $v:"; q aws backup list-recovery-points-by-backup-vault --region $R --backup-vault-name "$v" --query 'RecoveryPoints[].[RecoveryPointArn,ResourceType,BackupSizeInBytes]' --output text
done
h "S3 (bucket rỗng thì miễn phí)"
for b in $(aws s3api list-buckets --query 'Buckets[].Name' --output text); do
  n=$(python3 -c 'import boto3,sys
p=boto3.client("s3").get_paginator("list_object_versions")
print(sum(len(x.get("Versions",[]))+len(x.get("DeleteMarkers",[])) for x in p.paginate(Bucket=sys.argv[1])))' "$b" 2>&1 | tail -1)
  echo "    $b: $n phiên bản object"
done
h "ECR";               q aws ecr describe-repositories --region $R --query 'repositories[].repositoryName' --output text
h "SSM parameter (Standard miễn phí, Advanced 0,05 USD/tháng)"; q aws ssm describe-parameters --region $R --query 'Parameters[].[Name,Type,Tier]' --output text
h "Secrets Manager (0,40 USD/secret/tháng)"; q aws secretsmanager list-secrets --region $R --query 'SecretList[].Name' --output text
h "KMS key do bạn tạo (1 USD/tháng mỗi key)"
for k in $(aws kms list-keys --region $R --query 'Keys[].KeyId' --output text 2>/dev/null); do
  aws kms describe-key --region $R --key-id "$k" --query 'KeyMetadata.[KeyId,KeyManager,KeyState]' --output text 2>/dev/null | awk '$2=="CUSTOMER"{print "    "$0}'
done
h "CloudWatch alarm (0,10 USD/alarm/tháng)"; q aws cloudwatch describe-alarms --region $R --query 'MetricAlarms[].AlarmName' --output text
h "CloudWatch log group"; q aws logs describe-log-groups --region $R --query 'logGroups[].[logGroupName,storedBytes]' --output text
h "Route 53 hosted zone (0,50 USD/tháng)"; q aws route53 list-hosted-zones --query 'HostedZones[].Name' --output text
h "Lightsail";         q aws lightsail get-instances --region $R --query 'instances[].name' --output text
h "IAM role ec2-ssm-smart-erp (miễn phí)"
q aws iam list-attached-role-policies --role-name ec2-ssm-smart-erp --query 'AttachedPolicies[].PolicyName' --output text
for p in $(aws iam list-role-policies --role-name ec2-ssm-smart-erp --query 'PolicyNames[]' --output text 2>/dev/null); do
  echo "    inline $p:"; aws iam get-role-policy --role-name ec2-ssm-smart-erp --policy-name "$p" --query 'PolicyDocument.Statement[].[Action,Resource]' --output json | tr -d ' \n'; echo
done
h "Budget";            q aws budgets describe-budgets --account-id "$(aws sts get-caller-identity --query Account --output text)" --query 'Budgets[].[BudgetName,BudgetLimit.Amount]' --output text

h "Region khác (EC2 / RDS / EBS / ALB / NAT / EIP)"
for r in $(aws ec2 describe-regions --query 'Regions[].RegionName' --output text); do
  [ "$r" = "$R" ] && continue
  c=$(( $(aws ec2 describe-instances --region $r --query 'length(Reservations[].Instances[])' --output text 2>/dev/null || echo 0) \
      + $(aws rds describe-db-instances --region $r --query 'length(DBInstances)' --output text 2>/dev/null || echo 0) \
      + $(aws ec2 describe-volumes --region $r --query 'length(Volumes)' --output text 2>/dev/null || echo 0) \
      + $(aws elbv2 describe-load-balancers --region $r --query 'length(LoadBalancers)' --output text 2>/dev/null || echo 0) \
      + $(aws ec2 describe-nat-gateways --region $r --filter Name=state,Values=available --query 'length(NatGateways)' --output text 2>/dev/null || echo 0) \
      + $(aws ec2 describe-addresses --region $r --query 'length(Addresses)' --output text 2>/dev/null || echo 0) ))
  [ "$c" -gt 0 ] && echo "    $r: $c tài nguyên"
done
echo; echo "== Hết"
