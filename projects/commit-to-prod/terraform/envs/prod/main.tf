data "aws_availability_zones" "available" { state = "available" }

locals {
  azs = slice(data.aws_availability_zones.available.names, 0, 3)
}

# ---------------------------------------------------------------- network
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 6.0"

  name = var.cluster_name
  cidr = var.vpc_cidr
  azs  = local.azs

  private_subnets = [for i, _ in local.azs : cidrsubnet(var.vpc_cidr, 4, i)]
  public_subnets  = [for i, _ in local.azs : cidrsubnet(var.vpc_cidr, 8, 48 + i)]

  enable_nat_gateway = true
  single_nat_gateway = true # one NAT keeps the demo cheap; use one per AZ for real HA

  public_subnet_tags  = { "kubernetes.io/role/elb" = 1 }
  private_subnet_tags = { "kubernetes.io/role/internal-elb" = 1 }
}

# ---------------------------------------------------------------- registry
resource "aws_ecr_repository" "app" {
  name                 = "ai-pulse"
  image_tag_mutability = "IMMUTABLE" # a tag (git SHA) always means the same bytes
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration { encryption_type = "KMS" }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 50 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 50 }
      action       = { type = "expire" }
    }]
  })
}

# ---------------------------------------------------------------- cluster
module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 21.0"

  name               = var.cluster_name
  kubernetes_version = var.kubernetes_version

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  endpoint_public_access                   = true # lock down with endpoint_public_access_cidrs
  enable_cluster_creator_admin_permissions = true

  access_entries = {
    for i, arn in var.admin_principal_arns : "admin-${i}" => {
      principal_arn = arn
      policy_associations = {
        admin = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }
  }

  addons = {
    coredns                = {}
    kube-proxy             = {}
    eks-pod-identity-agent = { before_compute = true }
    vpc-cni                = { before_compute = true }
    aws-ebs-csi-driver     = { pod_identity_association = [{ role_arn = module.ebs_csi_identity.iam_role_arn, service_account = "ebs-csi-controller-sa" }] }
    metrics-server         = {}
  }

  eks_managed_node_groups = {
    general = {
      capacity_type  = "SPOT"
      instance_types = var.node_instance_types
      min_size       = 2
      max_size       = 5
      desired_size   = 3
      # Rolling node updates never take more than one node away at a time.
      update_config = { max_unavailable = 1 }
    }
  }
}

# gp3 default StorageClass for Prometheus.
resource "helm_release" "gp3" {
  name      = "gp3-storageclass"
  namespace = "kube-system"
  chart     = "${path.module}/charts/gp3-storageclass"

  depends_on = [module.eks]
}

# ---------------------------------------------------------------- pod identities
module "ebs_csi_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"

  name                      = "${var.cluster_name}-ebs-csi"
  attach_aws_ebs_csi_policy = true
}

module "lb_controller_identity" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.0"

  name                            = "${var.cluster_name}-aws-lbc"
  attach_aws_lb_controller_policy = true

  associations = {
    this = {
      cluster_name    = module.eks.cluster_name
      namespace       = "kube-system"
      service_account = "aws-load-balancer-controller"
    }
  }
}

# ---------------------------------------------------------------- AWS LB Controller
# Installed by Terraform, not Argo CD, because it needs two values only
# Terraform knows: the VPC ID and region. Nodes use IMDSv2 with a hop limit of 1
# (EKS module default), so pods cannot discover them from instance metadata.
resource "helm_release" "aws_lb_controller" {
  name       = "aws-load-balancer-controller"
  namespace  = "kube-system"
  repository = "https://aws.github.io/eks-charts"
  chart      = "aws-load-balancer-controller"
  version    = "3.8.0"

  values = [yamlencode({
    clusterName    = module.eks.cluster_name
    region         = var.region
    vpcId          = module.vpc.vpc_id
    replicaCount   = 2
    serviceAccount = { create = true, name = "aws-load-balancer-controller" } # IAM via Pod Identity
  })]

  depends_on = [module.eks, module.lb_controller_identity]
}

# ---------------------------------------------------------------- GitOps
# Terraform installs Argo CD and one root Application. Everything else
# (Argo Rollouts, monitoring, the app) is synced from git.
resource "helm_release" "argocd" {
  name             = "argo-cd"
  namespace        = "argocd"
  create_namespace = true
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-cd"
  version          = "10.20.12"

  values = [yamlencode({
    configs      = { params = { "server.insecure" = true } } # TLS ends at the ALB / port-forward
    server       = { replicas = 2 }
    repoServer   = { replicas = 2 }
    extraObjects = [yamldecode(file("${path.module}/../../../deploy/argocd/root.yaml"))]
  })]

  # The LB controller's webhooks must be up before Argo CD creates Services/Ingresses.
  depends_on = [module.eks, helm_release.aws_lb_controller]
}

# ---------------------------------------------------------------- CI runners
module "github_runner" {
  source = "../../modules/github-runner"

  name              = "${var.cluster_name}-runner"
  github_repo       = var.github_repo
  token_secret_name = var.runner_token_secret_name
  subnet_ids        = module.vpc.private_subnets
  vpc_id            = module.vpc.vpc_id
  desired_count     = var.runner_count
  labels            = ["aws", "linux", "x64"]
}
