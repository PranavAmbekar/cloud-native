"""Which popular open models run on your own machine? Writes own-machine.md.

    python examples/own_machine.py       # reads every model live from Hugging Face

One user, 8,192-token conversation, weights in 4-bit (the usual local setup, e.g. Q4 GGUF or
MLX 4-bit; gpt-oss as published, which is already 4-bit), KV cache in bf16.
"""

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_gpu_memory as g

DEVICES = ["RTX-4090", "RTX-5090", "M5-Pro-64GB", "M5-Max-128GB"]
MODELS = [
    "meta-llama/Llama-3.1-8B-Instruct",
    "Qwen/Qwen3-14B",
    "openai/gpt-oss-20b",
    "Qwen/Qwen3-30B-A3B",
    "Qwen/Qwen3-32B",
    "meta-llama/Llama-3.3-70B-Instruct",
    "openai/gpt-oss-120b",
    "Qwen/Qwen3-235B-A22B",
]
CONTEXT = 8192


def run(m: g.Model, device: str) -> str:
    spec = g.GPUS[device]
    weights = "published" if m.name.startswith("openai/gpt-oss") else "int4"
    p = g.plan(m, 1, spec.memory_gb, CONTEXT, weights, utilization=spec.usable or 0.90)
    if p.max_users < 1:
        need = p.weights_gb + p.reserve_gb + m.kv_bytes(CONTEXT) / g.GB
        return f"no (needs {need / (spec.usable or 0.90):.0f} GB)"
    if not spec.bandwidth_tbs:
        return "fits"
    s = g.speed(m, 1, spec.bandwidth_tbs, 1, CONTEXT, weights)
    return f"{s.tokens_per_s_per_user:.0f} tok/s"


def main() -> None:
    models = [g.load_model(r) for r in MODELS]
    head = "| Model | Params (active) | Weights | " + " | ".join(DEVICES) + " |"
    lines = [
        "# Which open models run on your own machine",
        "",
        (f"Generated {date.today()} by `examples/own_machine.py` with llm-gpu-memory {g.__version__}, from each "
         f"model's live Hugging Face config. One user, {CONTEXT:,}-token conversation, weights in 4-bit "
         "(gpt-oss as published, already 4-bit), KV cache bf16. Macs: 75% of unified memory, about what macOS "
         "lets the GPU use by default. RTX cards: 90%."),
        "",
        ("Speed is a ceiling from memory bandwidth (60% of peak). Local engines usually land below it, especially "
        "for small mixture-of-experts models. NVIDIA doesn't list the RTX 4090's bandwidth, so it shows fit only."),
        "",
        head,
        "|---|--:|--:|" + "---|" * len(DEVICES),
    ]
    for m in models:
        weights = "published" if m.name.startswith("openai/gpt-oss") else "int4"
        active = f" ({g._fmt(m.active_params)})" if m.experts else ""
        lines.append(f"| {m.name} | {g._fmt(m.params)}{active} | {m.weight_bytes(weights) / g.GB:.1f} GB | "
                     + " | ".join(run(m, d) for d in DEVICES) + " |")
    lines += ["", "Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/)."]
    (HERE / "own-machine.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[6:]))


if __name__ == "__main__":
    main()
