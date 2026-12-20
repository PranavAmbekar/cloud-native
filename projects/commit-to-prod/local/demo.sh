#!/usr/bin/env bash
# Free, local end-to-end demo on kind: monitoring + Argo Rollouts + the app,
# a zero-downtime canary, and an automatic rollback of a broken release.
#
#   ./local/demo.sh up        # cluster, monitoring, rollouts, app v1
#   ./local/demo.sh release   # canary to v2 while a probe counts failures
#   ./local/demo.sh bad       # canary a broken v3 -> analysis fails -> rollback
#   ./local/demo.sh down      # delete the cluster
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CLUSTER=commit-to-prod
NS=ai-pulse-local
CTX=kind-$CLUSTER
K="kubectl --context $CTX"
H="helm --kube-context $CTX"

build() { # build <tag> <version>
  docker build -q -t "ai-pulse:$1" --build-arg "APP_VERSION=$2" --build-arg "GIT_SHA=$1" "$ROOT/app" >/dev/null
  kind load docker-image "ai-pulse:$1" --name "$CLUSTER" >/dev/null
}

deploy() { # deploy <tag> [extra helm args]
  local tag=$1; shift
  $H upgrade --install ai-pulse "$ROOT/deploy/charts/ai-pulse" -n "$NS" --create-namespace \
    -f "$ROOT/deploy/envs/local/values.yaml" --set image.tag="$tag" \
    --set rollout.analysis.prometheusAddress=http://kube-prometheus-stack-prometheus.monitoring.svc:9090 "$@" >/dev/null
}

watch_rollout() {
  echo "--- rollout status (Ctrl-C is safe) ---"
  for _ in $(seq 1 60); do
    phase=$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.phase}')
    step=$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.currentStepIndex}')
    weight=$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.canary.weights.canary.weight}' 2>/dev/null || true)
    abort=$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.abort}')
    echo "$(date +%T) phase=$phase step=$step abort=${abort:-false} message=$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.message}')"
    if [[ "$phase" == "Healthy" && "$step" != "0" ]] || [[ "$abort" == "true" && "$phase" == "Degraded" ]]; then break; fi
    sleep 10
  done
  $K -n "$NS" get analysisrun -o custom-columns=NAME:.metadata.name,PHASE:.status.phase,MESSAGE:.status.message 2>/dev/null | tail -3
}

start_probe() {
  $K -n "$NS" delete pod probe --ignore-not-found >/dev/null
  $K apply -f "$ROOT/local/probe.yaml" >/dev/null
  $K -n "$NS" wait --for=condition=Ready pod/probe --timeout=60s >/dev/null
}

probe_result() {
  sleep 3
  $K -n "$NS" logs probe | tail -1
  echo "non-200 responses during the rollout: $($K -n "$NS" logs probe | grep -c ' got ' || true)"
}

case "${1:-}" in
  up)
    kind get clusters | grep -qx "$CLUSTER" || kind create cluster --config "$ROOT/local/kind-config.yaml"
    $H repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null
    $H repo add argo https://argoproj.github.io/argo-helm >/dev/null
    $H repo update >/dev/null
    $H upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack --version 96.9.1 \
      -n monitoring --create-namespace -f "$ROOT/local/monitoring-values.yaml" --wait --timeout 10m >/dev/null
    $H upgrade --install argo-rollouts argo/argo-rollouts --version 2.44.1 -n argo-rollouts --create-namespace \
      --set controller.metrics.enabled=true --set controller.metrics.serviceMonitor.enabled=true \
      --set controller.metrics.serviceMonitor.additionalLabels.release=kube-prometheus-stack \
      --set dashboard.enabled=true --wait >/dev/null
    build v1 1.0.0
    deploy v1
    $K -n "$NS" rollout status deploy/ai-pulse-traffic --timeout=120s >/dev/null
    for _ in $(seq 1 36); do
      [[ "$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.phase}')" == "Healthy" ]] && break
      sleep 5
    done
    phase=$($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.phase}')
    if [[ "$phase" != "Healthy" ]]; then
      echo "rollout is $phase: $($K -n "$NS" get rollout ai-pulse -o jsonpath='{.status.message}')" >&2
      exit 1
    fi
    $K -n "$NS" get rollout,pods
    echo "App:     kubectl --context $CTX -n $NS port-forward svc/ai-pulse-root 8080:80"
    echo "Grafana: kubectl --context $CTX -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80"
    echo "Rollouts dashboard: kubectl --context $CTX -n argo-rollouts port-forward svc/argo-rollouts-dashboard 3100:3100"
    ;;
  release)
    build v2 1.1.0
    start_probe
    deploy v2
    watch_rollout
    probe_result
    ;;
  bad)
    build v3 1.2.0
    start_probe
    deploy v3 --set faultErrorRate=0.3
    watch_rollout
    echo "--- stable image after the abort ---"
    $K -n "$NS" get rs -l app.kubernetes.io/name=ai-pulse \
      -o custom-columns=RS:.metadata.name,IMAGE:.spec.template.spec.containers[0].image,READY:.status.readyReplicas
    probe_result
    ;;
  down)
    kind delete cluster --name "$CLUSTER"
    ;;
  *) sed -n '2,10p' "$0"; exit 1 ;;
esac
