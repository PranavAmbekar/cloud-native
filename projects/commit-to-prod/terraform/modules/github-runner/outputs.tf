output "asg_name" { value = aws_autoscaling_group.runner.name }
output "role_arn" { value = aws_iam_role.runner.arn }
