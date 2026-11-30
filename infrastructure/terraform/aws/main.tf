# Toàn bộ phần TỐN TIỀN của Smart ERP trên AWS: RDS, EFS, máy A, launch template + ASG, hai ALB.
# Mục đích: khi tạm ngưng dự án thì `down.sh` (terraform destroy) để chi phí về 0, cần lại thì `up.sh` (terraform apply).
#
# KHÔNG nằm trong Terraform (miễn phí, giữ nguyên trên AWS): VPC mặc định, subnet (kể cả erp-private-*), security group,
# DB subnet group, IAM role/instance profile, chứng chỉ ACM, bucket S3 smart-erp-backup (rỗng), tham số SSM image-tag.
# Tham số SSM env-app (.env của tầng ứng dụng, tier Advanced có phí) do up.sh/down.sh đưa lên và gỡ xuống.
#
# Cách dùng: README.md cùng thư mục.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "smart-erp", ManagedBy = "terraform" }
  }
}

# ---------------------------------------------------------------- Tài nguyên có sẵn (miễn phí, không do Terraform tạo)
variable "region" {
  type    = string
  default = "ap-southeast-1"
}

variable "vpc_id" {
  type    = string
  default = "vpc-0d5572659bc21e663"
}

variable "subnet_ids" {
  description = "Hai subnet CÔNG KHAI (1a, 1b): hai ALB, máy A (1a) và ASG"
  type        = list(string)
  default     = ["subnet-0daded90e7fd87170", "subnet-0dc2597644133e822"]
}

variable "efs_subnet_ids" {
  description = "Subnet RIÊNG cho mount target EFS (mỗi AZ một mount target)"
  type        = map(string)
  default     = { "1a" = "subnet-02db2e3e8d2876bfc", "1b" = "subnet-041eb7fd5bba351cf" }
}

variable "db_subnet_group_name" {
  description = "DB subnet group mặc định đã được sửa để chỉ chứa ba subnet riêng erp-private-1a/1b/1c"
  type        = string
  default     = "default-vpc-0d5572659bc21e663"
}

variable "public_alb_sg_id" {
  type    = string
  default = "sg-0f50768e72274a9db" # erp-alb
}

variable "internal_alb_sg_id" {
  type    = string
  default = "sg-03efa6b89ff858711" # erp-internal-alb
}

variable "app_sg_id" {
  type    = string
  default = "sg-08ccdca34f4c9921c" # erp-app
}

variable "rds_sg_id" {
  type    = string
  default = "sg-0d389c58986f66eff" # erp-rds
}

variable "efs_sg_id" {
  type    = string
  default = "sg-0262d73a9cfb89813" # erp-efs
}

variable "certificate_arn" {
  type    = string
  default = "arn:aws:acm:ap-southeast-1:002530139989:certificate/c0d5bfff-2663-4a33-89a1-8f414207be58"
}

variable "instance_profile_name" {
  description = "Role của máy: đọc SSM /smart-erp/prod/env-app và image-tag, ghi S3 sao lưu, Session Manager"
  type        = string
  default     = "ec2-ssm-smart-erp"
}

variable "ssm_prefix" {
  type    = string
  default = "/smart-erp/prod"
}

# ---------------------------------------------------------------- Thông số chỉnh được khi dựng lại
variable "instance_type" {
  type    = string
  default = "m7i-flex.large"
}

variable "machine_a_private_ip" {
  description = "Cố định IP riêng của máy A: RABBITMQ_HOST trong env-app (máy ASG) trỏ vào IP này"
  type        = string
  default     = "172.31.40.5"
}

variable "asg_desired" {
  description = "Số máy ứng dụng trong ASG lúc dựng (ngoài máy A). 0 = chỉ chạy máy A cho rẻ"
  type        = number
  default     = 1
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.small"
}

variable "db_multi_az" {
  description = "true = như lúc bảo vệ (đắt gấp đôi). Mặc định false vì chỉ cần cho demo chịu lỗi"
  type        = bool
  default     = false
}

variable "git_branch" {
  description = "Nhánh mã nguồn máy mới clone về (compose file và script)"
  type        = string
  default     = "main"
}

variable "seed_services" {
  description = "Service chạy db:seed trên máy A ở lần dựng (DB mới hoàn toàn)"
  type        = string
  default     = "identity-service"
}

# ---------------------------------------------------------------- Dùng chung
# .env của tầng ứng dụng nằm trong SSM (up.sh đưa lên trước khi apply). Mật khẩu quản trị RDS lấy từ dòng
# MYSQL_ROOT_PASSWORD trong đó để RDS mới khớp với .env, không phải nhập tay. Giá trị này có trong terraform.tfstate:
# giữ state ở CloudShell, không commit.
data "aws_ssm_parameter" "env_app" {
  name = "${var.ssm_prefix}/env-app"
}

locals {
  db_password = trimspace(regex("(?m)^MYSQL_ROOT_PASSWORD=(.+)$", data.aws_ssm_parameter.env_app.value)[0])
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}
