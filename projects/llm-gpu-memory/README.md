# llm-gpu-memory

**How many GPUs does this model need, and how many users can it serve?**
Point it at any Hugging Face model and get a capacity plan for 1, 2, 4 and 8 GPUs.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/) · part of [cloud-native](../../README.md)

```bash
pip install "git+https://github.com/PranavAmbekar/cloud-native#subdirectory=projects/llm-gpu-memory"

llm-gpu-memory meta-llama/Llama-3.1-70B-Instruct --users 32
```

```text
meta-llama/Llama-3.1-70B-Instruct: 70.6B params, 80 layers, 8 KV heads x 128
weights bf16: 141.1 GB   KV cache bf16: 2.68 GB per 8,192-token conversation

GPUs               usable  weights  reserve  KV budget  max users
1 x H100-80GB        72.0    141.1      2.0      -71.1          0
2 x H100-80GB       144.0    141.1      4.0       -1.1          0
4 x H100-80GB       288.0    141.1      8.0      138.9         51  <-
8 x H100-80GB       576.0    141.1     16.0      418.9        156

32 users x 8,192 tokens: 4 x H100-80GB
```

Two H100s hold the 141 GB of weights on paper. After the serving engine's
default 90% memory cap and a small per-GPU reserve, **there is no room left
for a single conversation**. Four cards serve 51 users at 8K tokens.

Change one flag and the plan changes:

```text
$ llm-gpu-memory meta-llama/Llama-3.1-70B-Instruct --weights fp8 --kv fp8 --users 32
1 x H100-80GB        72.0     70.6      2.0       -0.6          0
2 x H100-80GB       144.0     70.6      4.0       69.4         51  <-
4 x H100-80GB       288.0     70.6      8.0      209.4        156
8 x H100-80GB       576.0     70.6     16.0      489.4        364

32 users x 8,192 tokens: 2 x H100-80GB
```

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
- **Scriptable:** `--json` for pipelines and dashboards. One file, standard
  library only, Python 3.10+.

## The memory model

For N GPUs running one model with tensor parallelism:

| Term | Formula | Default |
|---|---|---|
| usable | N × card GB × utilization | utilization 0.90 (vLLM's `gpu_memory_utilization`) |
| weights | parameters × bytes per weight | bf16 = 2 bytes; fp8/int8 = 1; int4 = 0.5 |
| reserve | N × per-GPU reserve | 2 GB: activations, CUDA graphs, buffers |
| KV budget | usable − weights − reserve | |
| KV per token | layers × 2 × KV heads × head dim × bytes | MLA: layers × (kv_lora_rank + rope dim) × bytes |
| max users | KV budget ÷ (KV per token × context) | |

Sizes are decimal GB (10⁹ bytes), the unit GPUs are sold in.

## Options

| Flag | Meaning |
|---|---|
| `--context` | tokens per conversation (default 8192) |
| `--users` | concurrent conversations you need; marks the smallest fit |
| `--gpu` / `--gpu-gb` | L4, A10G, L40S, A100-40GB, A100-80GB, H100-80GB, H200, MI300X, or any size |
| `--weights` / `--kv` | bf16, fp16, fp8, int8, int4, fp32 |
| `--utilization`, `--reserve-gb` | match your engine's settings |
| `--params` | override the parameter count (required with a local `config.json`) |
| `--json` | machine-readable output |

## What it does not model

- **Real conversations are shorter than the maximum.** This sizes for every
  user at full context: the case you must not run out of memory in. Paged KV
  caches (vLLM, SGLang, TensorRT-LLM) fit more users when prompts are shorter.
- **Prefix caching** shares memory between conversations with a common prefix.
- **Sliding-window layers** (Gemma, some Mistral models) cache less than the
  full context; this tool counts them as full layers, so it errs on the safe side.
- **Activation memory** grows with batch size and chunked-prefill settings;
  raise `--reserve-gb` if you run large prefill batches.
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
