# commit-to-prod

From the first commit to production, with zero downtime.

A complete, working delivery pipeline for a small web service, built the way
I would build it for a real team.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).

**Write-up:** [From First Commit to Production With Zero Downtime](../../blogs/commit-to-production-with-zero-downtime.md)

![Pipeline overview](docs/images/01-pipeline-overview.png)

| Stage | Tool | What it does here |
|---|---|---|
| Code | Python, FastAPI | **AI Pulse**: a page explaining what AI is, how it is changing the world and what compute it needs, plus a GPU-memory estimator API |
| CI | GitHub Actions on **self-hosted runners in AWS** | lint, test, image build, vulnerability scan, chart + Terraform validation on every PR |
| Supply chain | ECR (immutable tags), Trivy, cosign | image tag = git SHA, scanned before push, signed keyless with the workflow's OIDC identity |
| Infrastructure | **Terraform** | VPC, EKS, ECR, spot runner fleet, IAM via GitHub OIDC (no AWS keys in GitHub) |
| Delivery | **Argo CD** (GitOps) | git is the source of truth; a commit is a deploy, a revert is a rollback |
| Release | **Argo Rollouts** on **Kubernetes** | canary 10% → 25% → 50% → 100%, Prometheus analysis at every step, automatic rollback |
| Observability | Prometheus, Grafana, Alertmanager | SLO (99.9%), multi-window burn-rate alerts, dashboard, Slack routing, runbook links |

```
 developer ──PR──▶ GitHub ──▶ Actions (self-hosted runner, EC2 spot ASG)
                                │  lint · test · build · scan · helm/kubeconform · terraform validate
                     merge to main
                                │  build ▶ scan ▶ push ECR :<sha> ▶ cosign sign
                                ▼
                   commit: deploy/envs/staging tag = <sha>
                                │
                 Argo CD (in EKS) watches git ──sync──▶ Rollout (staging)
                                                        │ canary + Prometheus analysis
                                                        ▼ healthy
                 "promote" workflow opens PR: prod tag = <sha>  ── human review ──▶ merge
                                                        │
                                            Rollout (prod) canary ▶ 100%
                                                        │ or: SLO breach ▶ automatic abort ▶ alert to Slack
```

Full diagram and design choices: [docs/architecture.md](docs/architecture.md).

## What was actually tested

Everything below the AWS line runs on a laptop with `kind`, for free. These
numbers are from a real run (`local/demo.sh`, kind, 3 nodes, 4 replicas):

| Scenario | Result |
|---|---|
| Good release v1 → v2 | Canary 25% → 50% → 100% in 2 min 16 s. Probe sent 2,400+ requests during the rollout: **0 failed**. Analysis measured 100% success, p95 ≈ 5 ms on the canary pods only. |
| Broken release v3 (30% of API calls fail) | Analysis measured 73–76% success vs. the 99% bar. **Aborted automatically after ~60 s**, traffic back on v2. 65 of ~5,300 requests failed in that window (the canary's share). `AIPulseRolloutAborted` fired. |
| Revert in git | Rollout went straight back to Healthy on the stable ReplicaSet. |

![Failed canary analysis and automatic abort](docs/images/03-analysis-failed-rollback.png)

![Grafana: errors only on the canary's pod-template hash](docs/images/04-grafana-canary-errors.png)

Checks that pass locally: 17 unit/API tests, ruff, Docker build, `helm lint`
for 3 environments, kubeconform (13/13 resources incl. Argo CRDs),
`terraform validate` for both stacks, actionlint on all workflows.

The AWS part (Terraform apply, ALB traffic routing, the runner fleet) has
**not been applied**. It is validated statically: `terraform validate`, every
Helm value checked against the pinned upstream chart, Terraform module inputs
and defaults read from the module source, and the Kubernetes version checked
against the EKS standard-support list. That review found one real bug: the
node metadata hop limit of 1 would have stopped the AWS Load Balancer
Controller from discovering its VPC, so Terraform now passes `vpcId` and
`region`. Running it on AWS costs money: see [Cost](#cost).

## Repository layout

```
app/                     FastAPI service, tests, Dockerfile (non-root, multi-stage)
../../.github/workflows/commit-to-prod-*.yml   (GitHub only reads workflows at the repo root)
  ci                     PR checks (GitHub-hosted until SELF_HOSTED_RUNNERS=true)
  release                main → image → ECR → sign → bump staging tag
  promote                open a PR that promotes the staging tag to prod
  terraform              plan on PR (read-only role), apply behind an approval
terraform/
  bootstrap/             state bucket + GitHub OIDC roles (run once, by hand)
  envs/prod/             VPC, EKS, ECR, pod identities, Argo CD, runner fleet
  modules/github-runner/ ephemeral self-hosted runners on spot EC2
deploy/
  charts/ai-pulse/       Rollout, AnalysisTemplate, services, ALB ingress, HPA,
                         PDB, NetworkPolicy, PodMonitor, PrometheusRule, dashboard
  envs/{staging,prod,local}/values.yaml
  argocd/                app-of-apps: platform add-ons + the app per environment
  platform/              kube-prometheus-stack values (Alertmanager → Slack)
local/                   kind demo: up / release / bad / down
docs/                    architecture, setup, zero-downtime, runbook, images
```

## Run it locally (free)

Needs Docker, kind, kubectl and helm (and Python 3.11+ for `make test`).

```bash
make test               # unit + API tests
./local/demo.sh up      # kind cluster, Prometheus/Grafana, Argo Rollouts, app v1
./local/demo.sh release # canary to v2 while a probe counts failed requests
./local/demo.sh bad     # canary a broken v3 → analysis fails → automatic rollback
./local/demo.sh down
```

## Run it on AWS

Step by step in [docs/setup.md](docs/setup.md): bootstrap state + OIDC,
store a runner token, `terraform apply`, point Argo CD at the repo, and push.

## Cost

Rough on-demand prices in ap-south-1 (Mumbai). Check the AWS pricing pages before you apply.

| Item | ≈ per month (24×7) |
|---|---|
| EKS control plane | $73 |
| 3 × t3.large-class spot workers | $45–60 |
| NAT gateway (single) | $35 + data |
| ALB | $20 |
| Runner (1 spot instance, weekdays 09:00–21:00) | $8–12 |
| EBS, ECR, S3, CloudWatch | $5–10 |
| **Total** | **≈ $190–215** |

For a demo: apply, record, `terraform destroy` the same day. That costs a few dollars.
Keep `kubernetes_version` in EKS standard support; extended support is $0.60/h instead of $0.10/h.

## Docs

- [Architecture and design choices](docs/architecture.md)
- [Setup on AWS](docs/setup.md)
- [How zero downtime actually works](docs/zero-downtime.md)
- [Runbook](docs/runbook.md) (every alert links here)

## License

MIT. Written from scratch for this project.
