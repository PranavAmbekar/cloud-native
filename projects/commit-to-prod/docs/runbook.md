# Runbook: AI Pulse

Every alert links to a section here. Each section says what the alert means,
how to confirm it, and what to do. Start with the dashboard
**AI Pulse — service overview** in Grafana.

Useful commands:

```bash
kubectl -n ai-pulse-prod get rollout ai-pulse
kubectl argo rollouts -n ai-pulse-prod get rollout ai-pulse --watch
kubectl -n ai-pulse-prod get analysisrun
kubectl -n ai-pulse-prod logs -l app.kubernetes.io/name=ai-pulse --tail=100
```

## error-budget-burn

`AIPulseErrorBudgetFastBurn` (critical) / `AIPulseErrorBudgetSlowBurn` (warning).

The share of 5xx responses is high enough to use up the 30-day error budget
(0.1% of requests) early: about 2 days at the fast-burn rate, about 5 days at
the slow one.

1. Did a deploy just happen? Check `kubectl -n <ns> get rollout ai-pulse`.
   If a canary is running, abort it: `kubectl argo rollouts -n <ns> abort ai-pulse`.
   Then revert the image tag commit in git, or Argo CD will try again.
2. Which route fails? Dashboard panel "5xx ratio by pod-template hash" and
   `sum by (route,status) (rate(http_requests_total{namespace="<ns>",status=~"5.."}[5m]))`.
3. Only some pods? Delete them; the Rollout replaces them.
4. Every pod, no deploy: check the node group and recent cluster events
   (`kubectl get events -A --sort-by=.lastTimestamp | tail -50`).

## high-latency

`AIPulseHighLatency`: p95 above 0.5 s for 10 minutes.

1. CPU throttled? `kubectl top pods -n <ns>`; compare to the 70% HPA target.
2. HPA at `maxReplicas`? Raise it in `deploy/envs/<env>/values.yaml` through a PR.
3. Nodes full (pods Pending)? The managed node group scales on spot capacity;
   check `kubectl get nodes` and the ASG activity in the EC2 console.

## no-ready-pods

`AIPulseNoReadyPods`: the service is down.

1. `kubectl -n <ns> get pods` and `describe` one: image pull error, probe failure, Pending?
2. Image pull error after a deploy: the tag in git does not exist in ECR.
   Revert the tag commit.
3. Pending: node group out of capacity or spot interrupted. Scale the node group
   or add instance types.

## crashloop

`AIPulsePodCrashLooping`

`kubectl -n <ns> logs <pod> --previous`. Usual causes: bad config value in the
values file, OOMKilled (raise the memory limit), or a startup bug in a new
version (abort the rollout).

## rollout-aborted

`AIPulseRolloutAborted`: canary analysis failed and Argo Rollouts sent all
traffic back to the stable version. Users only saw the canary share for a few
minutes.

1. `kubectl -n <ns> get analysisrun` and `describe` the failed one to see which
   metric failed (success-rate or latency-p95) and the measured values.
2. Fix forward with a new commit, or revert the tag commit so git matches what
   is running.
3. If the analysis itself was wrong (for example, no traffic), fix the
   AnalysisTemplate and retry: `kubectl argo rollouts -n <ns> retry rollout ai-pulse`.
