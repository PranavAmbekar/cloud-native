"""What AI costs in five industries: GPUs, speed, money and energy, computed. Writes industry-sizing.md.

    python examples/industry_sizing.py       # reads every model live from Hugging Face

Each scenario states its own assumptions (people, how many are in a conversation at the busiest
moment, conversation length, model). Peak concurrency is the number that sizes the hardware: it
is an assumption, so change it to yours and re-run. Servers hold up to 8 GPUs; bigger loads get
more identical servers (replicas) behind a load balancer.
"""

import math
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_gpu_memory as g


@dataclass
class Scenario:
    key: str
    title: str
    who: str
    people: int  # for a cost per person; 0 when that isn't meaningful
    peak: int  # conversations open at the busiest moment
    model: str
    weights: str
    context: int
    gpu: str
    why: str


SCENARIOS = [
    Scenario("coding", "Software: a coding assistant for 500 engineers",
             "500 engineers; at the busiest hour 1 in 5 has a request in flight", 500, 100,
             "Qwen/Qwen3-Coder-30B-A3B-Instruct", "bf16", 32768, "H100-80GB",
             "Code needs long context: 32K tokens holds several files and the conversation."),
    Scenario("bank", "Banking: a support assistant for 1 million customers, on-premises",
             "1,000,000 customers; 2,000 chats open at the busiest moment", 1_000_000, 2000,
             "meta-llama/Llama-3.3-70B-Instruct", "fp8", 8192, "H100-80GB",
             "Customer data can't leave the bank, so it runs on the bank's own GPUs."),
    Scenario("factory", "Manufacturing: an offline maintenance-manual assistant on one small GPU",
             "a plant's technicians, no internet on the floor", 0, 0,
             "Qwen/Qwen2.5-7B-Instruct", "int8", 16384, "L4",
             "Offline: one 72 W L4 card in a box at the factory. The question is how many technicians it serves."),
    Scenario("hospital", "Healthcare: private note summaries for 300 doctors",
             "300 doctors; 60 summarising at once at shift change", 300, 60,
             "openai/gpt-oss-120b", "published", 16384, "H100-80GB",
             "Patient notes stay in the hospital: an open model on its own server, long notes (16K tokens)."),
    Scenario("shop", "Retail: an order and FAQ chatbot for an online shop",
             "a shop with 20,000 visitors a day; 40 chats open at peak", 0, 40,
             "Qwen/Qwen3-4B-Instruct-2507", "bf16", 4096, "L4",
             "Short chats (4K tokens) with a small model on the cheapest cloud GPU."),
]


def size(s: Scenario, m: g.Model) -> dict:
    spec = g.GPUS[s.gpu]
    plans = [g.plan(m, n, spec.memory_gb, s.context, s.weights) for n in g.TP_SIZES]
    offer = g.cheapest(s.gpu)
    if s.peak == 0:  # capacity question: what one card serves
        p = plans[0]
        sp = g.speed(m, 1, spec.bandwidth_tbs, p.max_users, s.context, s.weights)
        return {"servers": 1, "gpus_per_server": 1, "users_per_server": p.max_users, "speed": sp,
                "hourly": offer.per_gpu_hour, "kwh": g.energy_kwh_per_million(spec.watts, 1, sp),
                "watts": spec.watts}
    fit = g.smallest_fit(plans, s.peak)
    if fit:
        servers, per_server, gpus = 1, s.peak, fit.gpus
    else:  # replicas of the 8-GPU server
        best = plans[-1]
        servers = math.ceil(s.peak / best.max_users)
        per_server, gpus = math.ceil(s.peak / servers), best.gpus
    sp = g.speed(m, gpus, spec.bandwidth_tbs, per_server, s.context, s.weights)
    return {"servers": servers, "gpus_per_server": gpus, "users_per_server": per_server, "speed": sp,
            "hourly": offer.per_gpu_hour * gpus * servers,
            "kwh": g.energy_kwh_per_million(spec.watts, gpus, sp), "watts": spec.watts * gpus * servers}


def main() -> None:
    lines = [
        "# What AI costs in five industries, computed",
        "",
        (f"Generated {date.today()} by `examples/industry_sizing.py` with llm-gpu-memory {g.__version__}, from "
         f"each model's live Hugging Face config. GPU prices: cheapest listed on-demand, checked "
         f"{g.PRICES_CHECKED}; buying or reserving GPUs costs much less per hour. Peak concurrency is an "
         "assumption in each scenario: change it and re-run. GPU cost only: no staff, storage or network."),
        "",
    ]
    for s in SCENARIOS:
        m = g.load_model(s.model)
        r = size(s, m)
        month = r["hourly"] * g.HOURS_PER_MONTH
        total_gpus = r["servers"] * r["gpus_per_server"]
        lines += [f"## {s.title}", "", f"{s.why}", "",
                  f"- Who: {s.who}",
                  f"- Model: `{s.model}` ({g._fmt(m.params)} params"
                  + (f", {g._fmt(m.active_params)} active" if m.experts else "")
                  + f"), weights {s.weights}, {s.context:,}-token conversations",
                  (f"- Hardware: {r['servers']} x server of {r['gpus_per_server']} x {s.gpu} "
                  f"({total_gpus} GPU{'s' if total_gpus > 1 else ''}), {r['users_per_server']} conversations per server"),
                  (f"- Speed: about {r['speed'].tokens_per_s_per_user:.0f} tokens/s per person at that load "
                  "(upper bound)"),
                  f"- GPU cost{' (cloud on-demand equivalent; this box would be bought)' if s.peak == 0 else ''}: "
                  f"${r['hourly']:,.2f} an hour, ${month:,.0f} a month"
                  + (f", ${month / s.people:,.2f} per person per month" if s.people else ""),
                  (f"- GPU power: {r['watts']:,.0f} W at rated maximum; "
                  f"{r['kwh']:.2f} kWh per 1M output tokens"), ""]
    lines += [
        ("Speeds are upper bounds from memory bandwidth (60% of peak) with every conversation at full length; "
         "real chats are shorter, so the same hardware usually serves more people. Measure your own "
         "endpoint with [llm-slo](../../llm-slo/) before launch."),
        "",
        "Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).",
    ]
    (HERE / "industry-sizing.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
