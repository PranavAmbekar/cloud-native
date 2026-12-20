# How zero downtime actually works

"Zero downtime" is not one setting. It is a chain, and every link has to hold.
These are the links in this project and what breaks if one is missing.

## 1. A new pod gets traffic only when it can serve it

- `startupProbe` on `/healthz` gives the process up to 60 s to boot without
  the liveness probe killing it.
- `readinessProbe` on `/readyz` decides when the pod joins the Service.
- On EKS, the namespace label `elbv2.k8s.aws/pod-readiness-gate-inject` adds a
  readiness gate. The pod only counts as Ready once **the ALB** reports the
  target healthy. Without it, Kubernetes can take an old pod away while the
  ALB is still registering the new one.

## 2. An old pod stops getting traffic before it stops serving

When a pod is deleted, two things happen at the same time: the kubelet sends
SIGTERM, and the endpoint is removed from the Service and the ALB. The second
one is slower. If the app exits on SIGTERM straight away, requests still in
flight to it fail.

- `preStop: sleep 15` keeps the container serving while kube-proxy and the
  ALB catch up.
- After that, uvicorn gets SIGTERM, stops accepting connections and drains
  in-flight requests (`--timeout-graceful-shutdown 20`).
- `terminationGracePeriodSeconds: 45` > 15 + 20, so nothing gets SIGKILLed
  mid-request.
- The ALB `deregistration_delay` (30 s) lets existing connections finish.

## 3. Capacity never drops during the rollout

- Rollout `maxUnavailable: 0`, `maxSurge: 25%`: new pods first, then old ones go.
- PodDisruptionBudget `minAvailable: 2` protects against node drains and spot
  interruptions that happen during a rollout.
- Topology spread across zones and nodes, so one node or zone going away
  doesn't take most replicas with it.
- Managed node group `max_unavailable = 1` for node upgrades.

## 4. A bad version can't reach everyone

The links above stop the *mechanics* of a deploy from dropping requests. They
do nothing if the new version itself is broken. That is what the canary and
its analysis are for:

- Traffic moves in steps. Prometheus checks success rate and p95 latency of
  the canary pods every 30 s.
- Two failed checks are tolerated (one noisy scrape shouldn't roll back a good
  release). The third failure aborts: traffic goes back to stable at once,
  because the stable ReplicaSet was never scaled down.

## Measured locally

From `local/demo.sh` on kind (4 replicas, 25% steps, 1-minute pauses):

- Good release: 0 failed requests out of 2,400+ during the full rollout.
- Broken release (30% of API calls fail): aborted 62 s after it started.
  65 failed requests out of ~5,300 in that window, all from the one canary pod.
  With ALB routing at 10%, the first step would expose even fewer.

## What this does not cover

- **Database migrations.** Two versions run side by side during a canary, so
  schema changes have to be backward compatible (expand, deploy, contract).
  This app has no database, on purpose.
- **Long-lived connections** (WebSockets, streaming) need a longer drain than
  20 s.
