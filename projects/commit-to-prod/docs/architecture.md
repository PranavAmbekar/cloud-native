# Architecture and design choices

```mermaid
flowchart LR
  dev[Developer] -->|pull request| gh[GitHub repo]
  gh -->|jobs| runner[Self-hosted runners<br/>EC2 spot ASG, ephemeral]
  runner -->|OIDC: assume role| iam[AWS IAM]
  runner -->|push :sha| ecr[(ECR<br/>immutable tags)]
  runner -->|commit staging tag| gh
  subgraph EKS
    argocd[Argo CD] -->|sync| roll[Argo Rollouts]
    roll --> stg[ai-pulse-staging]
    roll --> prd[ai-pulse-prod]
    prom[Prometheus] -->|analysis queries| roll
    prom --> am[Alertmanager] -->|Slack| oncall[On-call]
    graf[Grafana] --> prom
  end
  gh -->|watched by| argocd
  ecr --> stg
  ecr --> prd
  alb[ALB<br/>weighted target groups] --> stg
  alb --> prd
  users[Users] --> alb
```

## The path of one commit

1. **PR opened.** `ci.yml` runs on the self-hosted runners: ruff, pytest, image
   build + Trivy scan, `helm lint` + kubeconform for every environment,
   `terraform fmt` + `validate`. If Terraform changed, `terraform.yml` posts a
   plan made with a read-only role.
2. **Merged to main.** `release.yml` builds the image once, scans it, pushes it
   to ECR as `ai-pulse:<git sha>` and signs it with cosign (keyless, the
   workflow's OIDC identity). It then commits the new tag into
   `deploy/envs/staging/values.yaml`.
3. **Staging.** Argo CD sees the commit and syncs. Argo Rollouts starts a canary
   and runs the AnalysisTemplate against Prometheus: success rate ≥ 99% and
   p95 ≤ 500 ms, measured only on the canary pods. A traffic generator makes
   sure there is something to measure.
4. **Promotion.** Someone runs `promote.yml`. It opens a PR that copies the
   staging tag into `deploy/envs/prod/values.yaml`. Reviewing that PR is the
   production gate; merging it is the deploy.
5. **Prod.** Same canary, longer pauses (10% → 25% → 50% → 100%). If the
   analysis fails, Argo Rollouts aborts, traffic goes back to the stable
   version, and `AIPulseRolloutAborted` goes to Slack with a runbook link.

## Why these choices

**Self-hosted runners on EC2, not ARC on the cluster.** The runners have to
exist before the cluster does (they run the Terraform that builds it), and a CI
job should not share nodes with production. Each runner is *ephemeral*: it
registers, takes exactly one job, deregisters and starts over, so jobs never
see each other's workspace. Spot instances with several types, no SSH (SSM
only), IMDSv2 only, and a schedule that scales to zero at night.

**GitHub OIDC instead of access keys.** Three roles, each trusting a specific
subject: `ci` only from `refs/heads/main` and only ECR push on one repository;
`tf-plan` from pull requests with ReadOnlyAccess; `tf-apply` only from the
`production` environment, which needs a reviewer.

**Image tag = git SHA, ECR tags immutable.** A tag always means the same bytes,
so "what is running" is answered by `git log deploy/envs/prod`. There is no
`latest` anywhere, and the chart refuses to render without a tag.

**GitOps with Argo CD.** CI never talks to the cluster. It changes git; Argo CD
pulls. Cluster credentials never leave the cluster, drift is reverted
(`selfHeal`), and a rollback is `git revert`. Terraform installs Argo CD
and one root Application; everything else (Argo Rollouts,
monitoring, the app) is an Application in `deploy/argocd/apps`. The one
exception is the AWS Load Balancer Controller: Terraform installs it, because
it needs the VPC ID and region and the nodes (IMDSv2, hop limit 1) won't let
pods look them up.

**Argo Rollouts canary, not a plain Deployment.** A RollingUpdate with good
probes already avoids downtime from the *rollout*. It does nothing about a
*bad version*: it will happily roll 100% of pods onto a build that returns 500s.
The canary limits the blast radius to the canary's share of traffic and makes
the rollback decision from metrics, without a person watching a dashboard.

**ALB traffic routing.** With the AWS Load Balancer Controller, Argo Rollouts
sets exact weights on two target groups, so 10% means 10% of requests
regardless of how many pods exist. Locally (kind) the chart falls back to
replica-ratio canaries.

**PodMonitor, not ServiceMonitor.** During a canary the stable Service only
selects stable pods. The analysis needs metrics from the canary pods, labelled
with `rollouts_pod_template_hash` so stable and canary can be told apart.

**SLO burn-rate alerts.** Alerting on "error rate > 1%" pages people for blips
and misses slow leaks. The two alerts follow the Google SRE workbook:
a fast burn (14.4× over 1 h and 5 m, pages) and a slow burn (6× over 6 h and
30 m, ticket). Every alert carries a `runbook_url`.

**One cluster, two namespaces.** Staging and prod share a cluster to keep the
demo affordable. For a real system, run them on separate clusters (or
accounts) and point the staging Applications at the staging cluster.

## Things I would add for a real team

- External Secrets Operator for the Slack webhook and other secrets.
- Kyverno or a Sigstore policy controller to admit only images signed by this
  repo's workflow.
- Separate AWS accounts for staging and prod, and a permissions boundary on the
  apply role.
- Argo CD notifications to the PR that triggered a deploy.
- Per-AZ NAT gateways and an on-demand node floor.
