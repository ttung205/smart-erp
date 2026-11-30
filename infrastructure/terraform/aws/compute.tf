# Tầng máy: máy A (RabbitMQ, Mongo, chat, notification, giám sát, chạy migration) đứng riêng, tầng ứng dụng không trạng
# thái chạy trong ASG. Cả hai dựng từ Ubuntu 24.04 gốc (không còn golden AMI để khỏi trả tiền snapshot): user data tự cài
# Docker, mount EFS, clone mã nguồn, lấy .env từ SSM rồi deploy. Mỗi máy mất khoảng 5-8 phút để sẵn sàng.

locals {
  user_data_vars = {
    region           = var.region
    ssm_prefix       = var.ssm_prefix
    efs_id           = aws_efs_file_system.files.id
    internal_lb_host = aws_lb.internal.dns_name
    machine_a_ip     = var.machine_a_private_ip
    git_branch       = var.git_branch
    seed_services    = var.seed_services
  }
}

resource "aws_instance" "a" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_ids[0]
  private_ip                  = var.machine_a_private_ip
  vpc_security_group_ids      = [var.app_sg_id]
  iam_instance_profile        = var.instance_profile_name
  associate_public_ip_address = true # kéo image GHCR, nối SSM (không dùng NAT Gateway để khỏi tốn tiền)

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2 # container (sao lưu) cũng lấy được credential của role
  }

  root_block_device {
    volume_size           = 30
    volume_type           = "gp3"
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/user-data.sh.tftpl", merge(local.user_data_vars, { role = "a" }))

  tags = { Name = "smart-erp-app-a" }

  # Máy A chạy rds-init và migration ngay khi khởi động nên DB và EFS phải sẵn sàng trước
  depends_on = [aws_db_instance.main, aws_efs_mount_target.private]

  lifecycle {
    # AMI Ubuntu mới ra hay sửa user data không được làm Terraform thay máy A đang chạy
    ignore_changes = [ami, user_data]
  }
}

resource "aws_launch_template" "app" {
  name                   = "erp-app-lt"
  image_id               = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  update_default_version = true

  iam_instance_profile {
    name = var.instance_profile_name
  }

  network_interfaces {
    device_index                = 0
    associate_public_ip_address = true
    security_groups             = [var.app_sg_id]
  }

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  block_device_mappings {
    device_name = "/dev/sda1"
    ebs {
      volume_size           = 30
      volume_type           = "gp3"
      delete_on_termination = true
    }
  }

  user_data = base64encode(templatefile("${path.module}/user-data.sh.tftpl", merge(local.user_data_vars, { role = "b" })))

  tag_specifications {
    resource_type = "instance"
    tags          = { Name = "erp-app-asg" }
  }
}

resource "aws_autoscaling_group" "app" {
  name                      = "erp-app-asg"
  vpc_zone_identifier       = var.subnet_ids
  min_size                  = var.asg_desired
  desired_capacity          = var.asg_desired
  max_size                  = 3
  health_check_type         = "EC2"
  health_check_grace_period = 900 # dựng từ Ubuntu gốc chậm hơn golden AMI
  default_cooldown          = 300

  launch_template {
    id      = aws_launch_template.app.id
    version = "$Latest"
  }

  tag {
    key                 = "Name"
    value               = "erp-app-asg"
    propagate_at_launch = true
  }

  # Máy ASG dùng RabbitMQ của máy A và schema do máy A migrate
  depends_on = [aws_instance.a]

  lifecycle {
    # Target group gắn bằng aws_autoscaling_attachment (alb.tf)
    ignore_changes = [load_balancers, target_group_arns]
  }
}

# 300 request mỗi máy mỗi phút trên tg-erp-web thì thêm máy (tối đa 3). Tạo 2 CloudWatch alarm, bị xóa theo khi destroy.
resource "aws_autoscaling_policy" "requests" {
  name                      = "erp-requests-per-target"
  autoscaling_group_name    = aws_autoscaling_group.app.name
  policy_type               = "TargetTrackingScaling"
  estimated_instance_warmup = 240

  target_tracking_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ALBRequestCountPerTarget"
      resource_label         = "${aws_lb.public.arn_suffix}/${aws_lb_target_group.public["web"].arn_suffix}"
    }
    target_value = 300
  }

  depends_on = [aws_autoscaling_attachment.public]
}
