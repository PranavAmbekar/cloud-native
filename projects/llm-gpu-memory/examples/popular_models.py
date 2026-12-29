"""What the 12 most-downloaded open models need to serve 100 users. Writes popular-models.md.

    python examples/popular_models.py            # reads every model live from Hugging Face

Selection (re-check when re-running): Hugging Face text-generation models sorted by downloads,
original publisher only (no GGUF files, quantized repacks or community fine-tunes), at least
3B parameters, one entry per size.
"""

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_gpu_memory as g

SELECTED = "2026-12-28"
MODELS = [  # in download order on SELECTED
    "deepseek-ai/DeepSeek-V3.2",
    "Qwen/Qwen3-14B",
    "Qwen/Qwen3-4B-Instruct-2507",
    "Qwen/Qwen2.5-7B-Instruct",
    "openai/gpt-oss-20b",
    "Qwen/Qwen3-8B",
    "Qwen/Qwen3-32B",
    "meta-llama/Llama-3.1-8B-Instruct",
    "Qwen/Qwen2.5-3B-Instruct",
    "deepseek-ai/DeepSeek-R1",
    "Qwen/Qwen3-Coder-30B-A3B-Instruct",
    "openai/gpt-oss-120b",
]
USERS, CONTEXT = 100, 8192
GPUS = ("H100-80GB", "H200")  # try H100 first; H200 only if 8 x H100 cannot hold it


def row(ref: str) -> dict:
    m = g.load_model(ref)
    weights = "published" if m.published_bytes else "bf16"
    for gpu in GPUS:
        spec, offer = g.GPUS[gpu], g.cheapest(gpu)
        plans = [g.plan(m, n, spec.memory_gb, CONTEXT, weights) for n in g.TP_SIZES]
        fit = g.smallest_fit(plans, USERS)
        if fit:
            s = g.speed(m, fit.gpus, spec.bandwidth_tbs, USERS, CONTEXT, weights)
            c = g.cost(offer.per_gpu_hour, fit.gpus, USERS, s)
            return {"model": ref, "params": m.params, "weights_gb": fit.weights_gb,
                    "kv_gb": m.kv_bytes(CONTEXT) / g.GB, "gpus": f"{fit.gpus} x {gpu}",
                    "tok_s": s.tokens_per_s_per_user, "per_user_month": c.usd_per_user_month,
                    "max_on_fit": fit.max_users}
    return {"model": ref, "params": m.params, "weights_gb": m.weight_bytes(weights) / g.GB,
            "kv_gb": m.kv_bytes(CONTEXT) / g.GB, "gpus": "more than 8 x H200", "tok_s": None,
            "per_user_month": None, "max_on_fit": None}


def main() -> None:
    rows = [row(r) for r in MODELS]
    lines = [
        f"# What 12 popular open models need to serve {USERS} users",
        "",
        (f"Generated {date.today()} by `examples/popular_models.py` with llm-gpu-memory {g.__version__}. "
        f"Models: the most-downloaded on Hugging Face on {SELECTED} (rule in the script). "
        f"Each user holds a {CONTEXT:,}-token conversation. Weights at their published size; KV cache in bf16. "
        f"Cheapest listed on-demand price (checked {g.PRICES_CHECKED})."),
        "",
        "| Model | Params | Weights as shipped | Memory per conversation | GPUs for 100 users | Tokens/s per user | $ per user per month |",
        "|---|--:|--:|--:|---|--:|--:|",
    ]
    for r in rows:
        tok = f"{r['tok_s']:.0f}" if r["tok_s"] else "-"
        cost = f"${r['per_user_month']:,.2f}" if r["per_user_month"] else "-"
        lines.append(f"| {r['model']} | {g._fmt(r['params'])} | {r['weights_gb']:.1f} GB | {r['kv_gb']:.2f} GB "
                     f"| {r['gpus']} | {tok} | {cost} |")
    lines += [
        "",
        ("Speed is an upper bound from memory bandwidth (60% of peak). Mixture-of-experts models read only the "
        "experts their batch is routed to; with 100 users that is nearly all of them. Not modelled: prefix "
        "caching, speculative decoding, DeepSeek V3.2's small sparse-attention index cache."),
        "",
        "Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).",
    ]
    (HERE / "popular-models.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[6:6 + 2 + len(rows)]))


if __name__ == "__main__":
    main()
