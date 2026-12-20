# One-time bootstrap, applied by a human with local state:
#   - S3 bucket for remote state (native S3 locking, no DynamoDB table)
#   - GitHub OIDC provider and the two roles the workflows assume
# No long-lived AWS keys ever go into GitHub.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { project = "commit-to-prod", managed-by = "terraform" } }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "github_repo" {
  description = "owner/name of the GitHub repository allowed to assume the roles"
  type        = string
  default     = "PranavAmbekar/cloud-native"
}

data "aws_caller_identity" "me" {}

locals {
  state_bucket = "commit-to-prod-tfstate-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket" "state" {
  bucket = local.state_bucket
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "aws:kms" }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# Trust policy: only this repo, and only the listed refs/environments.
data "aws_iam_policy_document" "trust" {
  for_each = {
    # CI: build + push images from main.
    ci = ["repo:${var.github_repo}:ref:refs/heads/main"]
    # Plan on any PR (read-only role).
    tf-plan = ["repo:${var.github_repo}:pull_request"]
    # Apply only from the protected "production" environment (needs a reviewer).
    tf-apply = ["repo:${var.github_repo}:environment:production"]
  }
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = each.value
    }
  }
}

resource "aws_iam_role" "gha" {
  for_each             = data.aws_iam_policy_document.trust
  name                 = "gha-commit-to-prod-${each.key}"
  assume_role_policy   = each.value.json
  max_session_duration = 3600
}

# CI may only push to the one ECR repository.
data "aws_iam_policy_document" "ci" {
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
      "ecr:DescribeImages", "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart",
    ]
    resources = ["arn:aws:ecr:${var.region}:${data.aws_caller_identity.me.account_id}:repository/ai-pulse"]
  }
}

resource "aws_iam_role_policy" "ci" {
  role   = aws_iam_role.gha["ci"].id
  policy = data.aws_iam_policy_document.ci.json
}

resource "aws_iam_role_policy_attachment" "plan" {
  role       = aws_iam_role.gha["tf-plan"].name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

# Plan also needs to read and lock state.
data "aws_iam_policy_document" "state" {
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }
  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/*"]
  }
}

resource "aws_iam_role_policy" "plan_state" {
  role   = aws_iam_role.gha["tf-plan"].id
  policy = data.aws_iam_policy_document.state.json
}

# Apply builds VPC/EKS/IAM, so it needs broad rights. It is gated by a GitHub
# environment with required reviewers. Tighten to a permissions boundary for
# anything beyond a demo account.
resource "aws_iam_role_policy_attachment" "apply" {
  role       = aws_iam_role.gha["tf-apply"].name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}

output "state_bucket" { value = aws_s3_bucket.state.bucket }
output "role_arns" { value = { for k, r in aws_iam_role.gha : k => r.arn } }
