output "alb_dns_name" {
  description = "Trỏ CNAME erp.transportbooking.xyz về giá trị này (ở pavietnam.vn)"
  value       = aws_lb.public.dns_name
}

output "internal_alb_dns_name" {
  description = "Đã tự ghi vào .env của mọi máy qua user data (INTERNAL_LB_HOST)"
  value       = aws_lb.internal.dns_name
}

output "machine_a_id" {
  description = "Mở Session Manager vào máy A: aws ssm start-session --target <giá trị này>"
  value       = aws_instance.a.id
}

output "rds_endpoint" {
  value = aws_db_instance.main.address
}

output "efs_id" {
  value = aws_efs_file_system.files.id
}
