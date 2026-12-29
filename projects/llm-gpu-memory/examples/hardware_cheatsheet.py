"""The AI hardware cheat-sheet: 8 devices x 5 workloads, computed. Writes hardware-cheatsheet.md.

    python examples/hardware_cheatsheet.py       # reads every model live from Hugging Face

For each workload and device: the fewest devices (1, 2, 4 or 8; one for a laptop) that hold it,
the speed each user gets, the cost per user per month at the cheapest listed on-demand price,
and GPU energy per 1M output tokens.
"""

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_gpu_memory as g

DEVICES = ["L4", "L40S", "A100-80GB", "H100-80GB", "H200", "MI300X", "RTX-5090", "M5-Max-128GB"]
LAPTOP = ["RTX-5090", "M5-Max-128GB"]  # renting a data-center GPU for one person is not the question
# (title, model, users, context, weights, devices)
WORKLOADS = [
    ("Team chatbot, small model", "meta-llama/Llama-3.1-8B-Instruct", 32, 8192, "bf16", DEVICES),
    ("Company chatbot, 70B in fp8", "meta-llama/Llama-3.3-70B-Instruct", 32, 8192, "fp8", DEVICES),
    ("Long documents, 32K tokens each", "Qwen/Qwen2.5-7B-Instruct", 8, 32768, "bf16", DEVICES),
    ("Open mixture-of-experts at scale", "openai/gpt-oss-120b", 64, 8192, "published", DEVICES),
    ("One developer, coding model on their own machine", "Qwen/Qwen3-30B-A3B", 1, 8192, "int4", LAPTOP),
]


def size(m: g.Model, device: str, users: int, context: int, weights: str) -> dict:
    spec = g.GPUS[device]
    sizes = (1,) if spec.usable else g.TP_SIZES
    plans = [g.plan(m, n, spec.memory_gb, context, weights, utilization=spec.usable or 0.90) for n in sizes]
    fit = g.smallest_fit(plans, users)
    if not fit:
        return {"fit": None, "max": sizes[-1]}
    s = g.speed(m, fit.gpus, spec.bandwidth_tbs, users, context, weights) if spec.bandwidth_tbs else None
    offer = g.cheapest(device)
    c = g.cost(offer.per_gpu_hour, fit.gpus, users, s) if offer else None
    kwh = g.energy_kwh_per_million(spec.watts, fit.gpus, s) if spec.watts else None
    return {"fit": fit.gpus, "tok_s": s.tokens_per_s_per_user if s else None,
            "per_user_month": c.usd_per_user_month if c else None, "kwh": kwh}


def cell(r: dict) -> list[str]:
    if r["fit"] is None:
        return [f"doesn't fit on {r['max']}", "", "", ""]
    return [str(r["fit"]),
            f"{r['tok_s']:.0f}" if r["tok_s"] else "-",
            f"${r['per_user_month']:,.2f}" if r["per_user_month"] else "-",
            f"{r['kwh']:.2f}" if r["kwh"] is not None else "-"]


def main() -> None:
    lines = [
        "# The AI hardware cheat-sheet, computed",
        "",
        (f"Generated {date.today()} by `examples/hardware_cheatsheet.py` with llm-gpu-memory {g.__version__}, "
         f"from each model's live Hugging Face config. Prices: cheapest listed on-demand, checked "
         f"{g.PRICES_CHECKED}. Every user holds a full conversation of the stated length."),
        "",
        ("Columns: devices needed (1, 2, 4 or 8 in one server; one for a laptop) · tokens per second each user "
        "gets · GPU cost per user per month · GPU energy in kWh per 1M output tokens at rated power."),
        "",
    ]
    summary = []
    for title, ref, users, context, weights, devices in WORKLOADS:
        m = g.load_model(ref)
        moe = (f", mixture of experts ({g._fmt(m.active_params)} active)" if m.experts else "")
        lines += [f"## {title}", "",
                  (f"`{ref}` ({g._fmt(m.params)} params{moe}), {users} {'user' if users == 1 else 'users'} x "
                  f"{context:,} tokens, weights {weights}."),
                  "", "| Device | Devices needed | Tokens/s per user | $ per user per month | kWh per 1M tokens |",
                  "|---|--:|--:|--:|--:|"]
        best = None
        for d in devices:
            r = size(m, d, users, context, weights)
            lines.append(f"| {d} | " + " | ".join(cell(r)) + " |")
            if r.get("per_user_month") and (best is None or r["per_user_month"] < best[1]):
                best = (d, r["per_user_month"], r["fit"])
        if users == 1:
            lines += ["", ("With one user and only a few billion active parameters, speed is limited by more than "
                           "memory bandwidth (kernel launches, sampling, the CPU), so real speeds are often well "
                           "below this ceiling. Measure yours with [llm-slo](../../llm-slo/).")]
        lines.append("")
        if devices is DEVICES:
            summary.append((title, best))
    lines += ["## Cheapest rented option per workload", "", "| Workload | Device | $ per user per month |",
              "|---|---|--:|"]
    for title, best in summary:
        lines.append(f"| {title} | {best[2]} x {best[0]} | ${best[1]:,.2f} |" if best else f"| {title} | - | - |")
    lines += [
        "",
        ("Not every device has every number. MI300X: no on-demand price in the built-in list yet. "
         "RTX 5090 and Macs: no on-demand price (you buy them), and Apple doesn't publish chip power. "
         "Speed is an upper bound from memory bandwidth (60% of peak); energy counts GPUs at rated power only."),
        "",
        "Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).",
    ]
    (HERE / "hardware-cheatsheet.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
