# llm-slo

**How many users can your LLM endpoint serve before the answers get too slow?**
Point it at any OpenAI-compatible endpoint. It ramps up concurrent users, streams real
requests, and tells you the most users that still meet your latency SLO, with an exit code
you can put in CI.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/) · part of [cloud-native](../../README.md)

```bash
pip install "git+https://github.com/PranavAmbekar/cloud-native#subdirectory=projects/llm-slo"

llm-slo sweep http://127.0.0.1:11434/v1 --model qwen2.5:0.5b --slo-ttft 3 --slo-tpot 0.1
```

```text
qwen2.5:0.5b at http://127.0.0.1:11434/v1: 200-word prompts, 128 output tokens

 users  reqs  err  TTFT p50  TTFT p95  TPOT p50  TPOT p95 tok/s/user tok/s total  goodput  SLO
     1     8    0       482       749        15        18         68          52     100%  pass
     2     8    0       757       992        26        36         38          60     100%  pass
     4    16    0     2,059     2,346        43        48         23          67     100%  pass
     8    32    0     9,773    14,256        62        75         16          55      12%  FAIL
    16    64    0    26,650    32,254        57        84         18          57       6%  FAIL

times in ms. SLO: p95 TTFT <= 3,000 ms, p95 TPOT <= 100 ms

max users within SLO: 4 (67 output tokens/s in total)
```

That's a 0.5B model in Ollama on a laptop CPU, set to decode 4 requests at once
([full run and how to reproduce it](examples/laptop-ollama.md)). From 4 to 16 users the
total throughput doesn't grow, but the wait before the first word goes from 2.3 s to 32 s.
A tokens-per-second dashboard would look healthy the whole time.

Works with vLLM, SGLang, TGI, Ollama, llama.cpp's server, LM Studio and hosted APIs: anything
serving `/v1/chat/completions` with streaming.

## The two numbers that matter

| Metric | What the user feels | Measured as |
|---|---|---|
| **TTFT**, time to first token | the blank screen before the answer starts | first streamed content (or reasoning) token − request sent |
| **TPOT**, time per output token | how fast the answer types itself out | (last token − first token) ÷ (tokens − 1) |

Each level reports p50 and p95 of both, total output tokens per second, errors, and
**goodput**: the share of requests that met both targets on their own. A level passes when
p95 TTFT and p95 TPOT are within the SLO and errors stay under `--max-errors` (1%). The
answer is the highest level that passed with every level below it passing too.

Token counts come from the server's `usage` when it sends one, otherwise from the number
of streamed chunks.

## Closed loop flatters your server: test with random arrivals too

By default each simulated user sends the next request when the last one ends (closed loop).
When the server slows down, those users slow down with it, so the queue never builds. Real
users don't wait for each other. `--rates` sends requests at random (Poisson) arrival times
instead, and times each one from when it was due:

```bash
llm-slo sweep http://127.0.0.1:11434/v1 --model qwen2.5:0.5b --rates 0.2,0.3,0.4,0.5 --seconds-per-level 90
```

On the same laptop setup, the closed-loop test completed 0.63 requests a second with a p95
first-token wait of 2-2.5 s. Random arrivals at only 0.5 a second waited **25 s** at p95
([both runs](examples/open-vs-closed-loop.md)). Size for the open-loop number.

## Use it as a CI gate

```bash
llm-slo sweep "$ENDPOINT" --model my-model --concurrency 8,16,32 --require 16
```

Exits 2 if 16 users don't fit the SLO, so a new model, quantization or engine flag that
makes things slower fails the pipeline instead of the launch. `--json` gives every number
for your own checks.

## Alert on the SLO in production (vLLM + Prometheus)

A load test tells you the limit before launch. In production you need to know when you're
spending the latency budget too fast. `llm-slo rules` writes Prometheus recording and alert
rules for vLLM's own histograms:

```bash
llm-slo rules --ttft 2.5 --tpot 0.1 --objective 0.99 > vllm-slo-rules.yml
```

- **SLOs:** 99% of requests get the first token within 2.5 s
  (`vllm:time_to_first_token_seconds`), and 99% generate at 0.1 s per token or faster
  (`vllm:request_time_per_output_token_seconds`), per `model_name`.
- **Alerts:** multiwindow burn rates from the Google SRE workbook. Page when the 1% budget
  burns 14.4x too fast (1 h and 5 min windows) or 6x (6 h and 30 min); open a ticket when
  it burns faster than it lasts (3 days and 6 h). The long window proves it's real; the short
  one clears the alert as soon as it stops.
- **Targets must be bucket boundaries** of vLLM's histograms, or the share of fast requests
  can't be counted exactly. It refuses others and lists the nearby boundaries.
- **Prometheus 3 rewrites `le="1.0"` to `le="1"`**, so the rules match both forms.

[`prometheus/vllm-slo-rules.yml`](prometheus/vllm-slo-rules.yml) is the default output.
[`prometheus/vllm-slo-rules.test.yml`](prometheus/vllm-slo-rules.test.yml) unit-tests every alert with
`promtool test rules`: a model with 50% slow requests pages, one at 2% opens a ticket, one at
0.8% stays quiet. CI runs it on Prometheus 3.14. Add `--selector 'namespace="llm"'` to scope it,
and `--by` to alert per another label.

## Try it without a GPU

```bash
llm-slo mock --port 8000 --batch 8 &
llm-slo sweep http://127.0.0.1:8000/v1 --model mock --concurrency 1,4,8,16 --slo-ttft 0.5 --slo-tpot 0.05
```

The mock engine decodes up to `--batch` requests together, with each step getting slower as
the batch grows, like a memory-bound GPU. Requests beyond the batch wait in a queue. It's
what the tests and CI run against.

## Options

| Flag | Meaning |
|---|---|
| `--concurrency` | users to try, e.g. `1,2,4,8,16,32` (default) |
| `--rates`, `--seconds-per-level` | open loop instead: requests per second to offer, each for 60 s by default |
| `--slo-ttft`, `--slo-tpot` | p95 targets in seconds (defaults 2 and 0.1) |
| `--max-errors` | share of failed requests allowed per level (default 0.01) |
| `--require N` | exit 2 unless N users (or N requests/s with `--rates`) pass |
| `--prompt-words`, `--max-tokens` | request shape: 200 words in (about 260 tokens), 128 tokens out |
| `--requests-per-user` | requests per level = users × this (default 4, at least 8) |
| `--no-stop` | keep going after two failing levels in a row |
| `--seed` | repeat a run's prompts exactly (default: random, so the engine's prompt cache can't flatter a rerun) |
| `--api-key-env` | environment variable holding the API key (default `OPENAI_API_KEY`); keys are never taken as flags |
| `--warmup` | requests sent first and not counted (default 2) |
| `--json` | machine-readable output |
| `rules --ttft --tpot --objective --selector --by` | Prometheus SLO rules for vLLM (see above) |

## Why another load tester

[GuideLLM](https://github.com/vllm-project/guidellm), NVIDIA's
[GenAI-Perf](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html)
and vLLM's own benchmark scripts are thorough: many load shapes, datasets, rate modes and
reports. Use them for deep benchmarking. llm-slo is one file with no dependencies that
answers the capacity question an SRE asks before a launch, with a pass/fail you can gate on.

It pairs with [llm-gpu-memory](../llm-gpu-memory/): that one predicts users from the model
and the hardware; this one measures them on the real engine.

## What it does not do

- **Steady arrival rates only.** Open-loop mode is Poisson at a fixed rate per level; real
  traffic also has daily peaks and spikes. Test at your peak rate, not your average.
- **Synthetic prompts.** Random words, one size per run. Real chats vary in length, and
  shared system prompts make prefix caching help more than it does here.
- **One client machine.** At very high concurrency the client itself can become the
  bottleneck; watch its CPU.
- **TPOT per chunk.** If a server sends several tokens per chunk and no `usage`, token
  counts and TPOT are approximate.
- **No cost or quality.** It measures speed only. Check answers separately.
- **The alert rules cover latency only, for vLLM's metric names.** Failed requests need your
  gateway's or ingress's error metrics; other engines (SGLang, TGI) name their histograms
  differently. The bucket lists come from vLLM's main branch (checked 2026-12-29): re-check
  them against the version you run.

## Development

```bash
pip install pytest==9.2.0 ruff==0.17.8
ruff check . && pytest -q
```

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/). Questions or a
number that looks wrong? Message me on LinkedIn.
