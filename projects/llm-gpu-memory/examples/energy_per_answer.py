"""How much electricity does one AI answer use? Writes energy-per-answer.md.

    python examples/energy_per_answer.py       # reads every model live from Hugging Face

GPU energy only, at rated board power: no CPU, network or cooling. An answer is 500 output
tokens. Users fill the smallest server that holds them at 8,192 tokens each.
"""

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_gpu_memory as g

ANSWER_TOKENS, CONTEXT = 500, 8192
# (label, model, weights, gpu, users)
CASES = [
    ("Llama 3.1 8B, 1 user", "meta-llama/Llama-3.1-8B-Instruct", "bf16", "H100-80GB", 1),
    ("Llama 3.1 8B, 32 users", "meta-llama/Llama-3.1-8B-Instruct", "bf16", "H100-80GB", 32),
    ("Llama 3.3 70B fp8, 1 user", "meta-llama/Llama-3.3-70B-Instruct", "fp8", "H100-80GB", 1),
    ("Llama 3.3 70B fp8, 32 users", "meta-llama/Llama-3.3-70B-Instruct", "fp8", "H100-80GB", 32),
    ("gpt-oss 120B, 1 user", "openai/gpt-oss-120b", "published", "H100-80GB", 1),
    ("gpt-oss 120B, 64 users", "openai/gpt-oss-120b", "published", "H100-80GB", 64),
    ("DeepSeek V3.2, 1 user", "deepseek-ai/DeepSeek-V3.2", "published", "H200", 1),
    ("DeepSeek V3.2, 64 users", "deepseek-ai/DeepSeek-V3.2", "published", "H200", 64),
]
LOADS = (1.0, 0.3, 0.1)


def main() -> None:
    cache: dict[str, g.Model] = {}
    lines = [
        "# How much electricity one AI answer uses",
        "",
        (f"Generated {date.today()} by `examples/energy_per_answer.py` with llm-gpu-memory {g.__version__}. "
         f"One answer = {ANSWER_TOKENS} output tokens; each user holds an {CONTEXT:,}-token conversation. "
         "GPU energy at rated board power (H100 and H200: 700 W), on the fewest GPUs that hold the users. "
         "Load = how busy the GPUs are on average: idle time is billed to the answers that do run."),
        "",
        "| Case | GPUs | Wh per answer, always busy | at 30% busy | at 10% busy |",
        "|---|---|--:|--:|--:|",
    ]
    for label, ref, weights, gpu, users in CASES:
        m = cache.get(ref) or cache.setdefault(ref, g.load_model(ref))
        spec = g.GPUS[gpu]
        plans = [g.plan(m, n, spec.memory_gb, CONTEXT, weights) for n in g.TP_SIZES]
        fit = g.smallest_fit(plans, users)
        s = g.speed(m, fit.gpus, spec.bandwidth_tbs, users, CONTEXT, weights)
        wh = [g.energy_kwh_per_million(spec.watts, fit.gpus, s, load) * 1e3 * ANSWER_TOKENS / 1e6 for load in LOADS]
        lines.append(f"| {label} | {fit.gpus} x {gpu} | " + " | ".join(f"{w:.2f}" for w in wh) + " |")
    lines += [
        "",
        ("Rated power is the most a GPU draws; real draw while decoding is often lower, and a server adds CPU, "
         "memory, network and cooling on top (a data center's PUE is typically 1.1-1.6x). Prompt processing "
         "(prefill) is not counted. Speeds are bandwidth-bound upper bounds, so these are lower bounds on time "
         "and upper bounds on power: treat them as estimates of the right size, not measurements."),
        "",
        "Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).",
    ]
    (HERE / "energy-per-answer.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[4:-3]))


if __name__ == "__main__":
    main()
