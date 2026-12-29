# cloud-native

Notes, guides and working projects on cloud-native and AI infrastructure.

By [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/), Site Reliability & Production Engineer. Connect on [LinkedIn](https://www.linkedin.com/in/pranav-a-a029921b1/) for new projects, or read the write-ups at [pranavambekar.github.io](https://pranavambekar.github.io).

## Projects

- [llm-gpu-memory](projects/llm-gpu-memory/): how many GPUs a Hugging Face model needs, how many concurrent users it can serve, how fast, what it costs and how much energy it uses. Data-center GPUs, RTX cards and Macs; mixture-of-experts aware. `pip install` and point it at a model id, or [use it in the browser](https://pranavambekar.github.io/gpu/).
- [llm-slo](projects/llm-slo/): how many users your LLM endpoint really serves within a latency SLO (time to first token, time per token, p95), measured against any OpenAI-compatible server with steady or random arrivals, a pass/fail exit code for CI, and tested Prometheus burn-rate alerts for vLLM.
- [commit-to-prod](projects/commit-to-prod/): a complete commit-to-production pipeline. GitHub Actions on self-hosted AWS runners, Terraform, EKS, Argo CD and Argo Rollouts canaries, Prometheus SLO alerts, and zero-downtime releases with automatic rollback. Write-up: [From First Commit to Production With Zero Downtime](blogs/commit-to-production-with-zero-downtime.md)

## Contents

- [blogs/](blogs/): long-form posts
- [cloud-providers/](cloud-providers/): service notes for AWS, Azure, GCP and Akamai/Linode
- [disaster-recovery/](disaster-recovery/): DR guides per cloud
- [tech-architecture/](tech-architecture/): architecture deep dives
- [docs/quick-reference/](docs/quick-reference/): comparison tables
