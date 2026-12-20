# Self-hosted GitHub Actions runners on spot EC2.
#
# Each instance runs an *ephemeral* runner in a loop: register -> take exactly
# one job -> deregister -> register again. No job ever sees another job's
# workspace, Docker cache aside. Instances have no SSH and no public IP; use
# SSM Session Manager to get a shell.

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_secretsmanager_secret" "pat" {
  name = var.token_secret_name
}

data "aws_region" "current" {}

resource "aws_security_group" "runner" {
  name_prefix = "${var.name}-"
  description = "GitHub runners: egress only"
  vpc_id      = var.vpc_id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  lifecycle { create_before_destroy = true }
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "runner" {
  name_prefix        = "${var.name}-"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

# The instance role can only read its own PAT. Workflows get AWS access
# separately through GitHub OIDC, scoped per job.
data "aws_iam_policy_document" "runner" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [data.aws_secretsmanager_secret.pat.arn]
  }
}

resource "aws_iam_role_policy" "runner" {
  role   = aws_iam_role.runner.id
  policy = data.aws_iam_policy_document.runner.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.runner.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "runner" {
  name_prefix = "${var.name}-"
  role        = aws_iam_role.runner.name
}

resource "aws_launch_template" "runner" {
  name_prefix = "${var.name}-"
  image_id    = data.aws_ssm_parameter.al2023.value
  user_data = base64encode(templatefile("${path.module}/user-data.sh.tftpl", {
    region         = data.aws_region.current.region
    secret_id      = data.aws_secretsmanager_secret.pat.arn
    repo           = var.github_repo
    labels         = join(",", var.labels)
    runner_version = var.runner_version
  }))

  iam_instance_profile { arn = aws_iam_instance_profile.runner.arn }
  vpc_security_group_ids = [aws_security_group.runner.id]

  metadata_options {
    http_tokens                 = "required" # IMDSv2 only
    http_put_response_hop_limit = 2          # containers in jobs can still reach IMDS
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size = var.volume_size_gb
      volume_type = "gp3"
      encrypted   = true
    }
  }

  tag_specifications {
    resource_type = "instance"
    tags          = { Name = var.name }
  }
}

resource "aws_autoscaling_group" "runner" {
  name_prefix         = "${var.name}-"
  min_size            = 0
  max_size            = max(var.desired_count, 1) * 3
  desired_capacity    = var.desired_count
  vpc_zone_identifier = var.subnet_ids

  mixed_instances_policy {
    instances_distribution {
      on_demand_percentage_above_base_capacity = 0
      spot_allocation_strategy                 = "price-capacity-optimized"
    }
    launch_template {
      launch_template_specification {
        launch_template_id = aws_launch_template.runner.id
        version            = "$Latest"
      }
      dynamic "override" {
        for_each = var.instance_types
        content { instance_type = override.value }
      }
    }
  }

  # Replace runners when the launch template changes (new runner version etc.).
  instance_refresh {
    strategy = "Rolling"
    preferences { min_healthy_percentage = 0 }
  }

  tag {
    key                 = "Name"
    value               = var.name
    propagate_at_launch = true
  }
}

# Scale to zero at night (IST) to save money; back up on weekday mornings.
resource "aws_autoscaling_schedule" "night" {
  scheduled_action_name  = "scale-to-zero"
  autoscaling_group_name = aws_autoscaling_group.runner.name
  recurrence             = "30 15 * * *" # 21:00 IST
  min_size               = 0
  max_size               = max(var.desired_count, 1) * 3
  desired_capacity       = 0
}

resource "aws_autoscaling_schedule" "morning" {
  scheduled_action_name  = "scale-up"
  autoscaling_group_name = aws_autoscaling_group.runner.name
  recurrence             = "30 3 * * 1-5" # 09:00 IST, Mon-Fri
  min_size               = 0
  max_size               = max(var.desired_count, 1) * 3
  desired_capacity       = var.desired_count
}
