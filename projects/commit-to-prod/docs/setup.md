# Setup on AWS

Takes about 40 minutes, most of it waiting for EKS. **This creates billable
resources** (≈ $6–7 a day, see the cost table in the README). Tear down at the end.

## 0. Prerequisites

- An AWS account you own, with admin credentials in your shell (`aws sts get-caller-identity`).
- Terraform ≥ 1.10, kubectl, helm, the GitHub CLI.
- This repository on GitHub, under your account.

## 1. Bootstrap: state bucket and GitHub OIDC roles (once, by hand)

```bash
cd terraform/bootstrap
terraform init
terraform apply -var github_repo=<you>/cloud-native
terraform output        # state_bucket, role_arns
```

This stack keeps its state locally on purpose: it creates the bucket that every
other stack uses. Its state holds only IAM and S3 resources; keep it safe or
import it later.

## 2. GitHub settings

Repository → Settings:

- **Variables** (Actions → Variables): `AWS_ACCOUNT_ID`, `AWS_REGION`
  (`ap-south-1`), `TF_STATE_BUCKET` (from step 1).
- **Environments**: `staging` (no rules) and `production` with *required
  reviewers* = you. The `tf-apply` role only trusts jobs in `production`.
- **Actions → General**: "Require approval for all external contributors".
- **Rules → Rulesets** for `main`: require a PR and the `ci` checks. Add
  *GitHub Actions* to the bypass list so `release.yml` can commit the staging
  tag (or use a GitHub App token instead).

## 3. Runner registration token

The runners mint their own short-lived registration tokens using a
fine-grained personal access token:

- github.com → Settings → Developer settings → Fine-grained tokens.
- Repository access: only this repo. Permission: **Administration: Read and write**.
- Expiry: 90 days (set a reminder to rotate).

Store it in Secrets Manager yourself, from your own shell, so it never appears
in Terraform state or in git:

```bash
aws secretsmanager create-secret --name commit-to-prod/github-runner-pat \
  --secret-string '<paste the token>'
```

## 4. First apply of the platform (by hand, once)

The runners are created by this stack, so the first apply can't run on them.

```bash
cd terraform/envs/prod
cp backend.hcl.example backend.hcl   # put the bucket name in
terraform init -backend-config=backend.hcl
terraform apply -var 'admin_principal_arns=["<your IAM/SSO role ARN>"]'
$(terraform output -raw kubeconfig_command)
```

After this, every Terraform change goes through a PR: plan on the PR, apply
after the `production` approval.

Check the runner registered: repository → Settings → Actions → Runners shows
one *Idle* runner with labels `self-hosted, aws, linux, x64`.

## 5. Point the manifests at your account

- `deploy/envs/{staging,prod}/values.yaml`: `image.repository` =
  `terraform output -raw ecr_repository_url`; set `ingress.host` and an ACM
  `ingress.certificateArn` if you have a domain (otherwise leave the host empty
  and use the ALB's DNS name).
- `deploy/argocd/**` and the Argo CD apps: `repoURL` if your repo name differs.
- Commit and push. Argo CD (already installed by Terraform) syncs the platform
  apps first (sync waves), then the app.

## 6. Slack alerts

Create an incoming webhook in Slack, then:

```bash
kubectl -n monitoring create secret generic alertmanager-slack --from-literal=url='<webhook URL>'
```

## 7. Look around

```bash
# Argo CD (user admin)
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
kubectl -n argocd port-forward svc/argo-cd-argocd-server 8080:80

# Grafana (user admin) → dashboard "AI Pulse — service overview"
kubectl -n monitoring get secret kube-prometheus-stack-grafana -o jsonpath='{.data.admin-password}' | base64 -d
kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80

# Watch a canary
kubectl argo rollouts -n ai-pulse-staging get rollout ai-pulse --watch
```

## 8. Ship something

Change a line in `app/src/aipulse/content.py`, open a PR, merge it. Then:
`release.yml` → staging canary → run **promote-to-prod** → review and merge
the PR → prod canary.

To see a rollback, merge a change that sets `faultErrorRate: "0.3"` in
`deploy/envs/staging/values.yaml`.

## 9. Tear down

Delete the Applications first so the AWS Load Balancer Controller removes the
ALBs (Terraform doesn't know about them and the VPC delete would hang):

```bash
kubectl -n argocd delete application root ai-pulse-staging ai-pulse-prod
kubectl get ingress -A          # wait until empty
cd terraform/envs/prod && terraform destroy
aws secretsmanager delete-secret --secret-id commit-to-prod/github-runner-pat
```

Keep `terraform/bootstrap` if you will come back; it costs cents.
