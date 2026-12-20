variable "name" { type = string }
variable "github_repo" { type = string }
variable "token_secret_name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }

variable "desired_count" {
  type    = number
  default = 1
}

variable "instance_types" {
  type    = list(string)
  default = ["t3.large", "t3a.large", "m6i.large"]
}

variable "labels" {
  type    = list(string)
  default = ["aws", "linux", "x64"]
}

variable "runner_version" {
  description = "actions/runner release, without the v"
  type        = string
  default     = "2.339.1"
}

variable "volume_size_gb" {
  type    = number
  default = 40
}
