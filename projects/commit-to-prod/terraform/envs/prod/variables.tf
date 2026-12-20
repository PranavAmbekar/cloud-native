variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "cluster_name" {
  type    = string
  default = "commit-to-prod"
}

variable "kubernetes_version" {
  description = "Pick a version in EKS *standard* support; extended support costs 6x per cluster-hour."
  type        = string
  default     = "1.36"
}

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "node_instance_types" {
  description = "Spot pool for the workers. Several types = fewer spot interruptions."
  type        = list(string)
  default     = ["t3.large", "t3a.large", "m6i.large", "m5.large"]
}

variable "github_repo" {
  type    = string
  default = "PranavAmbekar/cloud-native"
}

variable "runner_token_secret_name" {
  description = "Secrets Manager secret holding a fine-grained GitHub PAT (Administration: write on the repo) used only to mint runner registration tokens."
  type        = string
  default     = "commit-to-prod/github-runner-pat"
}

variable "runner_count" {
  type    = number
  default = 1
}

variable "admin_principal_arns" {
  description = "IAM principals that get cluster-admin through EKS access entries (your SSO role, the tf-apply role)."
  type        = list(string)
  default     = []
}
