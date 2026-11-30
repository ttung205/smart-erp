# Lớp dữ liệu: MySQL ở RDS (8 schema, database-per-service) và EFS (tệp đính kèm dùng chung giữa các máy).
# Dữ liệu chỉ là dữ liệu mẫu: destroy không giữ snapshot, apply tạo DB trống rồi máy A chạy migration và seed.

resource "aws_db_instance" "main" {
  # Giữ đúng identifier cũ nên endpoint không đổi (smart-erp-db.cnc026gogihf...), MYSQL_HOST trong env-app vẫn đúng.
  identifier     = "smart-erp-db"
  engine         = "mysql"
  engine_version = "8.4"
  instance_class = var.db_instance_class
  multi_az       = var.db_multi_az

  allocated_storage     = 20
  max_allocated_storage = 100
  storage_type          = "gp3"
  storage_encrypted     = true # khóa aws/rds do AWS quản lý (miễn phí)

  username = "admin"
  password = local.db_password

  db_subnet_group_name   = var.db_subnet_group_name
  vpc_security_group_ids = [var.rds_sg_id]
  publicly_accessible    = false
  parameter_group_name   = "default.mysql8.4"
  ca_cert_identifier     = "rds-ca-rsa2048-g1"

  backup_retention_period = 1
  backup_window           = "17:10-17:40"
  maintenance_window      = "wed:18:42-wed:19:12"
  monitoring_interval     = 0 # tắt Enhanced Monitoring (ghi log CloudWatch có phí)

  skip_final_snapshot      = true
  delete_automated_backups = true
  deletion_protection      = false
  apply_immediately        = true
}

resource "aws_efs_file_system" "files" {
  creation_token = "smart-erp-files"
  encrypted      = true
  tags           = { Name = "erp-efs" }
}

# Tắt sao lưu tự động của AWS Backup: recovery point tính phí và không bị xóa theo EFS.
resource "aws_efs_backup_policy" "files" {
  file_system_id = aws_efs_file_system.files.id
  backup_policy {
    status = "DISABLED"
  }
}

resource "aws_efs_mount_target" "private" {
  for_each = var.efs_subnet_ids

  file_system_id  = aws_efs_file_system.files.id
  subnet_id       = each.value
  security_groups = [var.efs_sg_id]
}
