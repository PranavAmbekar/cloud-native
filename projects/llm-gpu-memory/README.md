# llm-gpu-memory

**How many GPUs does this model need, how many users can it serve, how fast, and what will it cost?**
Point it at any Hugging Face model and get a capacity and cost plan for 1, 2, 4 and 8 GPUs.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/) · part of [cloud-native](../../README.md)

**No Python? Use it in your browser:** [pranavambekar.github.io/gpu](https://pranavambekar.github.io/gpu/).
Same formulas, checked against this tool in CI (`web/`). Settings go into the link, so you can share a result.

```bash
pip install "git+https://github.com/PranavAmbekar/cloud-native#subdirectory=projects/llm-gpu-memory"

llm-gpu-memory meta-llama/Llama-3.1-70B-Instruct --users 32 --provider aws
```

```text
meta-llama/Llama-3.1-70B-Instruct: 70.6B params, 80 layers, 8 KV heads x 128
weights bf16: 141.1 GB   KV cache bf16: 2.68 GB per 8,192-token conversation
price: aws p5.48xlarge us-east-1, $6.88/GPU-hour on demand (checked 2026-12-20)

GPUs             KV budget max users priced at tok/s/user   $/hour  $/user/mo  $/1M tok
1 x H100-80GB        -71.1         0         -          -        -          -         -
2 x H100-80GB         -1.1         0         -          -        -          -         -
4 x H100-80GB        138.9        51        32         35   $27.52       $628     $6.74  <-
8 x H100-80GB        418.9       156       156         29   $55.04       $258     $3.41

speed and cost are for the 'priced at' users, each at 8,192 tokens; $/1M tok assumes 100% load

32 users x 8,192 tokens: 4 x H100-80GB
```

Two H100s hold the 141 GB of weights on paper. After the serving engine's
default 90% memory cap and a small per-GPU reserve, **there is no room left
for a single conversation**. Four cards serve up to 51 users at 8K tokens; at 32
users each one gets about 35 tokens per second, and the GPUs cost $628 per user per
month at AWS on-demand prices.

Change one flag and the plan changes:

```text
$ llm-gpu-memory meta-llama/Llama-3.3-70B-Instruct --weights fp8 --kv fp8 --users 32 --provider aws --api-price 0.32
GPUs             KV budget max users priced at tok/s/user   $/hour  $/user/mo  $/1M tok
1 x H100-80GB         -0.6         0         -          -        -          -         -
2 x H100-80GB         69.4        51        32         35   $13.76       $314     $3.37  <-
4 x H100-80GB        209.4       156       156         29   $27.52       $129     $1.71
8 x H100-80GB        489.4       364       364         29   $55.04       $110     $1.46

speed and cost are for the 'priced at' users, each at 8,192 tokens; $/1M tok assumes 100% load

32 users x 8,192 tokens: 2 x H100-80GB
self-hosted $3.37 vs API $0.32 per 1M output tokens: 10.5x more expensive
```

fp8 halves the hardware. It still costs about 10x more per token than a hosted
API charging $0.32 per million output tokens (DeepInfra's listed price for Llama
3.3 70B Turbo, checked 2026-12-20). Renting GPUs by the hour rarely beats a busy
shared API on price; self-hosting wins on privacy, control and predictable latency.
Run your own numbers with `--load` (how busy your GPUs really are) and `--price`
(your negotiated rate).

## Why another calculator

- **Any model, by id.** Reads `config.json` and the published parameter count
  from Hugging Face; no hand-maintained model list. Gated Llama models work
  without a token (built-in shapes); set `HF_TOKEN` to read their config directly.
- **Answers the planning question:** max concurrent users per GPU count, and
  the smallest deployment for `--users N`. Exit code 2 when nothing fits, so
  it can gate a CI job or a capacity review.
- **Gets modern attention right.** Grouped-query attention (Llama, Qwen,
  Mistral) uses the KV head count, not the query heads. DeepSeek's latent
  attention caches a 576-wide compressed vector per layer; a calculator that
  trusts `num_key_value_heads: 128` overstates DeepSeek-V3's KV cache about 57x.
- **Multimodal configs** (`text_config`) and **MoE** models (all experts are
  counted, because all of them sit in memory) work as-is.
- **Speed and cost, not just memory:** tokens per second per user from memory
  bandwidth, $/hour, $/user/month and $/1M output tokens from dated public
  on-demand prices (`--prices` lists them with sources), and `--api-price` to
  compare with a hosted API.
- **Scriptable:** `--json` for pipelines and dashboards. One file, standard
  library only, Python 3.10+.

## Mixture-of-experts: fast for one user, not for a crowd

Mixtral 8x7B has 46.7B parameters, but each token is routed to 2 of its 8 experts, so a
token only uses 12.9B of them. All 46.7B still have to sit in GPU memory. What changes is
speed: a decode step reads only the experts its batch was sent to.

With uniform routing, a step with *B* tokens reads 1 − (1 − k/E)<sup>B</sup> of the experts
(k = experts per token, E = experts). Mixtral on 2 × H100, 8K tokens per user:

| Users | Experts read per step | Mixtral tok/s per user | Dense 46.7B tok/s per user |
|--:|--:|--:|--:|
| 1 | 25% | 150 | 43 |
| 2 | 44% | 90 | 42 |
| 4 | 68% | 58 | 41 |
| 8 | 90% | 43 | 39 |
| 32 | 100% | 31 | 31 |

One user gets 3.5× the speed of a dense model of the same size. By 8 users the advantage
is 10%, and by 32 it's gone. Models with many small experts hold out longer: DeepSeek-V3
(8 of 256) still reads only 64% of its experts with 32 users.

Active parameters are worked out from `config.json` (expert count, experts per token,
expert width, MoE layers) and match the model cards: Mixtral 12.9B, Qwen3-30B-A3B 3.3B,
Qwen3-235B-A22B 22.2B, Kimi K2 32.9B; gpt-oss-120b 5.75B (OpenAI's 5.1B leaves out the
output embedding) and DeepSeek-V3 40B (the checkpoint includes its extra prediction layer).

## Laptops, desktops and energy

`--gpu RTX-5090`, `RTX-4090`, `M5-Pro-64GB` and `M5-Max-128GB` size models for your own
machine. Macs default to 75% of unified memory, roughly what macOS lets the GPU use (it
varies by version: check `recommendedMaxWorkingSetSize` in your llama.cpp or Ollama log).
NVIDIA does not list the RTX 4090's bandwidth, so it shows memory only.

The kWh/1M column is GPU energy per million output tokens at the card's rated maximum
power (NVIDIA spec pages): GPUs only, no CPU, network or cooling.

## The hardware cheat-sheet

[examples/hardware-cheatsheet.md](examples/hardware-cheatsheet.md): 8 devices (L4 to H200,
MI300X, RTX 5090, M5 Max) across 5 workloads, with devices needed, speed per user, cost per
user and energy per 1M tokens. Regenerate it with `python examples/hardware_cheatsheet.py`.

More generated tables, each reproducible with the script next to it:
[which open models run on your own machine](examples/own-machine.md) (RTX and Mac, one user) and
[how much electricity one answer uses](examples/energy-per-answer.md) (by model, batch and load), and
[what AI costs in five industries](examples/industry-sizing.md) (software, banking, manufacturing,
healthcare, retail).

## What 12 popular open models need

[examples/popular-models.md](examples/popular-models.md): the most-downloaded open models on
Hugging Face, the GPUs each needs to serve 100 users, their speed and cost. Regenerate with
`python examples/popular_models.py`.

## The memory model

For N GPUs running one model with tensor parallelism:

| Term | Formula | Default |
|---|---|---|
| usable | N × card GB × utilization | utilization 0.90 (vLLM's `gpu_memory_utilization`) |
| weights | parameters × bytes per weight, or the checkpoint's real size | bf16 = 2 bytes; fp8/int8 = 1; int4 = 0.5; `published` = sum of its safetensors files |
| reserve | N × per-GPU reserve | 2 GB: activations, CUDA graphs, buffers |
| KV budget | usable − weights − reserve | |
| KV per token | layers × 2 × KV heads × head dim × bytes | MLA: layers × (kv_lora_rank + rope dim) × bytes |
| KV per conversation | KV per token ÷ layers × (full layers × context + sliding layers × min(context, window)) | sliding layers from the config's `layer_types` (gpt-oss, Gemma) |
| max users | KV budget ÷ KV per conversation | |
| weights read per step | dense: all weights; MoE: shared part + experts × (1 − (1 − k/E)^users) | uniform routing |
| step time | (weights read + users × KV per conversation) ÷ (N × bandwidth × efficiency) | efficiency 0.6 of peak bandwidth |
| tokens/s per user | 1 ÷ step time | |
| $/1M output tokens | $/hour ÷ (users × tokens/s per user × load × 3600) × 10⁶ | load 1.0 (always full) |
| kWh/1M output tokens | N × rated watts ÷ (users × tokens/s per user × load) × 10⁶ ÷ 3.6×10⁶ | GPUs only, at full power |

Sizes are decimal GB (10⁹ bytes), the unit GPUs are sold in.

## Options

| Flag | Meaning |
|---|---|
| `--context` | tokens per conversation (default 8192) |
| `--users` | concurrent conversations you need; marks the smallest fit |
| `--gpu` / `--gpu-gb` | L4, A10G, L40S, A100-40GB, A100-80GB, H100-80GB, H200, MI300X, RTX-4090, RTX-5090, M5-Pro-64GB, M5-Max-128GB, or any size |
| `--weights` / `--kv` | bf16, fp16, fp8, int8, int4, fp32; `--weights published` uses the checkpoint's real size (fp8 DeepSeek, 4-bit gpt-oss) |
| `--utilization`, `--reserve-gb` | match your engine's settings |
| `--params` | override the parameter count (required with a local `config.json`) |
| `--provider`, `--price` | use one provider's listed price, or your own $/GPU-hour |
| `--efficiency` | share of peak memory bandwidth reached while generating (default 0.6) |
| `--load` | average share of capacity in use, for $/1M tokens |
| `--api-price` | an API's $ per 1M output tokens to compare against |
| `--prices` | list the built-in prices with sources and the date checked |
| `--json` | machine-readable output |

## GPU prices

On-demand list prices, Linux, no commitment. Re-checked by hand; CI fails when
they are more than 120 days old, so the tool never quietly quotes stale prices.

```text
On-demand list prices, checked 2026-12-20 (re-check before quoting):

GPU        provider instance           region        $/GPU-hour
A100-40GB  aws      p4d.24xlarge       us-east-1           2.74
A100-80GB  lambda   HGX A100           us                  3.19
A100-80GB  azure    ND96amsr_A100_v4   eastus              4.10
H100-80GB  lambda   HGX H100           us                  4.59
H100-80GB  aws      p5.48xlarge        us-east-1           6.88
H100-80GB  gcp      a3-highgpu-8g      us-central1        11.06
H100-80GB  azure    ND96isr_H100_v5    eastus             12.29
H200       aws      p5e.48xlarge       us-east-1           7.91
L4         aws      g6.xlarge          us-east-1           0.81
L4         gcp      g2-standard-8      us-central1         0.85
L40S       aws      g6e.xlarge         us-east-1           1.86

Sources: cloud.google.com/products/compute/pricing/accelerator-optimized, instances.vantage.sh/aws/ec2/g6.xlarge, instances.vantage.sh/aws/ec2/g6e.xlarge, instances.vantage.sh/aws/ec2/p4d.24xlarge, instances.vantage.sh/aws/ec2/p5.48xlarge, instances.vantage.sh/aws/ec2/p5e.48xlarge, lambda.com/pricing, prices.azure.com/api/retail/prices
```

AWS's own instance pages don't list prices, so AWS numbers come from
instances.vantage.sh. Memory bandwidth and power come from NVIDIA's, AMD's and Apple's spec pages; GPUs
without a verified figure (A10G, A100 40GB, RTX 4090) show memory plans but no
speed or $/token. Spot, reserved and committed-use prices are much lower; pass
yours with `--price`.

## What it does not model

- **Real conversations are shorter than the maximum.** This sizes for every
  user at full context: the case you must not run out of memory in. Paged KV
  caches (vLLM, SGLang, TensorRT-LLM) fit more users when prompts are shorter.
- **Prefix caching** shares memory between conversations with a common prefix.
- **Sliding windows set only by `sliding_window`** (older Mistral configs) are
  counted as full layers, since Qwen configs carry the same field switched off.
  Layers listed as `sliding_attention` in `layer_types` (gpt-oss, Gemma) are capped.
- **Expert routing is assumed uniform.** Real routers favour some experts, so a batch
  reads somewhat fewer of them than the estimate, and MoE models are a little faster at
  medium batch sizes than shown. Expert weights are assumed to have the same precision as
  the rest of the model (gpt-oss keeps attention in bf16 and experts in 4-bit).
- **Energy** is the GPUs' rated maximum power, not a measurement: real draw while
  decoding is often lower, and servers add CPU, network and cooling on top.
- **Activation memory** grows with batch size and chunked-prefill settings;
  raise `--reserve-gb` if you run large prefill batches.
- **Speed is an upper bound for generation only.** It ignores prompt
  processing (prefill), compute limits, network between GPUs and scheduler
  overhead, and it assumes every user is at full context, which makes the
  per-token cost pessimistic for short chats. Measure your own engine and set
  `--efficiency` to match.
- **Cost covers GPUs only:** no storage, network egress, idle replicas or the
  people running it. Prompt (input) tokens are not priced separately.
- **Quality.** fp8, int8 and int4 trade some accuracy for memory. Measure on
  your own evaluation set before you ship.

Treat the output as a starting plan, then confirm with your engine's own
startup log, which reports the KV cache it actually allocated.

## Development

```bash
pip install pytest && pytest -q    # offline; uses real configs in tests/configs/
```

---

Questions or a model it gets wrong? Open an issue, or reach me on
[LinkedIn](https://www.linkedin.com/in/pranav-a-a029921b1/).
