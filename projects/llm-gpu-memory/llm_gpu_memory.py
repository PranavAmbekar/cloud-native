#!/usr/bin/env python3
"""llm-gpu-memory: GPUs, concurrent users, speed and cost for any LLM.

    llm-gpu-memory Qwen/Qwen2.5-7B-Instruct
    llm-gpu-memory meta-llama/Llama-3.1-70B-Instruct --users 32 --provider aws
    llm-gpu-memory meta-llama/Llama-3.3-70B-Instruct --weights fp8 --api-price 0.32
    llm-gpu-memory --prices

Reads the model's shape from Hugging Face (config.json + parameter count), then, for
1/2/4/8 GPUs (tensor parallel), reports:

    memory   usable = N x card GB x utilization (vLLM default 0.90)
             KV budget = usable - weights - N x reserve;  max users = KV budget / KV per conversation
    speed    decoding is memory-bandwidth bound: each step reads the weights plus the batch's KV cache,
             step time = bytes read / (N x bandwidth x efficiency);  tokens/s per user = 1 / step time
             mixture-of-experts: a step reads only the experts its batch is routed to, so one user is
             fast and a busy batch reads almost every expert
    energy   GPU board power x time: kWh per 1M output tokens (GPU only, at its rated maximum)
    cost     $/hour from dated public on-demand prices;  $/1M output tokens = $/hour / tokens per hour

Standard library only. Sizes are decimal GB (10^9 bytes), the unit GPUs are sold in.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

__version__ = "0.5.0"

GB = 1e9
HOURS_PER_MONTH = 730
BYTES = {"fp32": 4.0, "bf16": 2.0, "fp16": 2.0, "fp8": 1.0, "int8": 1.0, "int4": 0.5}


@dataclass(frozen=True)
class GPU:
    memory_gb: float
    bandwidth_tbs: float | None  # None: not verified from the vendor, so speed and cost-per-token are not shown
    watts: float | None = None  # rated maximum board power; None: not published by the vendor
    usable: float | None = None  # default share of memory a model may use, when not --utilization


# From the vendor spec pages. Data center (checked 2026-12-20, power 2026-12-29):
# nvidia.com/en-us/data-center/{h100,h200,a100,l4,l40s}/  (H100/H200 SXM "up to 700W", A100 SXM 400W);
# MI300X from AMD's data sheet (amd.com .../amd-instinct-mi300x-data-sheet.pdf: 5.3 TB/s peak, 750W max TBP).
# Desktop and laptop (checked 2026-12-29): nvidia.com/en-us/geforce/graphics-cards/compare/ (the RTX 4090's
# bandwidth is not listed there) and apple.com/macbook-pro/specs/ (M5 Max with 40-core GPU, M5 Pro).
# Apple does not publish chip power. macOS lets the GPU use about 75% of unified memory by default
# (Apple documents no fixed share; it varies by version: check recommendedMaxWorkingSetSize in your
# llama.cpp or Ollama log, and raise it with `sudo sysctl iogpu.wired_limit_mb=<MB>`).
GPUS = {
    "L4": GPU(24, 0.300, 72),
    "A10G": GPU(24, None),
    "L40S": GPU(48, 0.864, 350),
    "A100-40GB": GPU(40, None),
    "A100-80GB": GPU(80, 2.039, 400),
    "H100-80GB": GPU(80, 3.35, 700),
    "H200": GPU(141, 4.8, 700),
    "MI300X": GPU(192, 5.3, 750),
    "RTX-4090": GPU(24, None, 450),
    "RTX-5090": GPU(32, 1.792, 575),
    "M5-Pro-64GB": GPU(64, 0.307, None, 0.75),
    "M5-Max-128GB": GPU(128, 0.614, None, 0.75),
}

PRICES_CHECKED = "2026-12-20"


@dataclass(frozen=True)
class Offer:
    gpu: str
    provider: str
    instance: str
    gpus: int
    usd_per_hour: float  # whole instance, on demand, Linux
    region: str
    source: str

    @property
    def per_gpu_hour(self) -> float:
        return self.usd_per_hour / self.gpus


# On-demand list prices, checked on PRICES_CHECKED. Prices change: re-check before quoting.
# AWS from instances.vantage.sh (AWS's own instance pages do not list prices); Azure from the
# public Retail Prices API; Google Cloud from its accelerator-optimized pricing page; Lambda from
# lambda.com/pricing (per GPU, 8-GPU HGX machines).
PRICES = [
    Offer("H100-80GB", "aws", "p5.48xlarge", 8, 55.040, "us-east-1", "instances.vantage.sh/aws/ec2/p5.48xlarge"),
    Offer("H100-80GB", "azure", "ND96isr_H100_v5", 8, 98.32, "eastus", "prices.azure.com/api/retail/prices"),
    Offer("H100-80GB", "gcp", "a3-highgpu-8g", 8, 88.490000119, "us-central1",
          "cloud.google.com/products/compute/pricing/accelerator-optimized"),
    Offer("H100-80GB", "lambda", "HGX H100", 8, 8 * 4.59, "us", "lambda.com/pricing"),
    Offer("H200", "aws", "p5e.48xlarge", 8, 63.296, "us-east-1", "instances.vantage.sh/aws/ec2/p5e.48xlarge"),
    Offer("A100-80GB", "azure", "ND96amsr_A100_v4", 8, 32.77, "eastus", "prices.azure.com/api/retail/prices"),
    Offer("A100-80GB", "lambda", "HGX A100", 8, 8 * 3.19, "us", "lambda.com/pricing"),
    Offer("A100-40GB", "aws", "p4d.24xlarge", 8, 21.958, "us-east-1", "instances.vantage.sh/aws/ec2/p4d.24xlarge"),
    Offer("L40S", "aws", "g6e.xlarge", 1, 1.861, "us-east-1", "instances.vantage.sh/aws/ec2/g6e.xlarge"),
    Offer("L4", "aws", "g6.xlarge", 1, 0.805, "us-east-1", "instances.vantage.sh/aws/ec2/g6.xlarge"),
    Offer("L4", "gcp", "g2-standard-8", 1, 0.853624312, "us-central1",
          "cloud.google.com/products/compute/pricing/accelerator-optimized"),
]
PROVIDERS = sorted({o.provider for o in PRICES})

TP_SIZES = (1, 2, 4, 8)
HF = "https://huggingface.co"

# Gated model families whose config.json needs a token. Shapes copied from the
# public configs (num_hidden_layers, num_attention_heads, num_key_value_heads,
# hidden_size); used only when the config cannot be read.
KNOWN_SHAPES = {
    "llama-3.1-8b": {"num_hidden_layers": 32, "num_attention_heads": 32, "num_key_value_heads": 8, "hidden_size": 4096},
    "llama-3.1-70b": {"num_hidden_layers": 80, "num_attention_heads": 64, "num_key_value_heads": 8, "hidden_size": 8192},
    "llama-3.3-70b": {"num_hidden_layers": 80, "num_attention_heads": 64, "num_key_value_heads": 8, "hidden_size": 8192},
    "llama-3.1-405b": {"num_hidden_layers": 126, "num_attention_heads": 128, "num_key_value_heads": 8, "hidden_size": 16384},
}


def known_shape(ref: str) -> dict | None:
    key = ref.split("/")[-1].lower()
    return next((v for k, v in KNOWN_SHAPES.items() if key.startswith((k, f"meta-{k}"))), None)



def cheapest(gpu: str, provider: str | None = None) -> Offer | None:
    offers = [o for o in PRICES if o.gpu == gpu and (provider is None or o.provider == provider)]
    return min(offers, key=lambda o: o.per_gpu_hour) if offers else None


@dataclass(frozen=True)
class Model:
    name: str
    params: float
    layers: int
    kv_heads: int
    head_dim: int
    mla_dim: int = 0  # DeepSeek-style latent attention: cached width per layer, replaces 2 x kv_heads x head_dim
    sliding_layers: int = 0  # layers that only attend to the last `window` tokens (config layer_types)
    window: int = 0
    published_bytes: float | None = None  # size of the checkpoint's safetensors files, as shipped
    experts: int = 0  # mixture-of-experts: routed experts per MoE layer (0 = dense model)
    experts_per_token: int = 0  # experts each token is routed to
    expert_params: float = 0  # parameters in all routed experts, all MoE layers

    @property
    def active_params(self) -> float:
        """Parameters one token uses: everything except the experts it is not routed to."""
        if not self.experts:
            return self.params
        return self.params - self.expert_params * (1 - self.experts_per_token / self.experts)

    def experts_read(self, batch: int) -> float:
        """Share of routed experts a decode step touches with `batch` tokens, if routing is uniform:
        1 - (1 - k/E)^batch. One token reads k/E of them; a big batch reads nearly all."""
        if not self.experts:
            return 1.0
        return 1 - (1 - self.experts_per_token / self.experts) ** max(batch, 1)

    def kv_bytes_per_token(self, kv_dtype: str = "bf16") -> float:
        """Per token of context, counting every layer (the cost while the context is short)."""
        width = self.mla_dim if self.mla_dim else 2 * self.kv_heads * self.head_dim
        return self.layers * width * BYTES[kv_dtype]

    def kv_bytes(self, context: int, kv_dtype: str = "bf16") -> float:
        """One conversation of `context` tokens. Sliding-window layers keep at most `window` tokens."""
        per_layer = self.kv_bytes_per_token(kv_dtype) / self.layers
        full = self.layers - self.sliding_layers
        return per_layer * (full * context + self.sliding_layers * min(context, self.window))

    def weight_bytes(self, weights_dtype: str) -> float:
        """'published' = the checkpoint as shipped (fp8 DeepSeek, 4-bit gpt-oss); else params x precision."""
        if weights_dtype == "published":
            if not self.published_bytes:
                raise ValueError(f"{self.name}: published checkpoint size unknown; pick a precision")
            return self.published_bytes
        return self.params * BYTES[weights_dtype]

    def weight_bytes_read(self, weights_dtype: str, batch: int) -> float:
        """Weight bytes one decode step streams from memory for `batch` tokens.
        Dense models read everything; MoE models read the shared part plus the experts hit."""
        total = self.weight_bytes(weights_dtype)
        if not self.experts:
            return total
        share = self.expert_params / self.params
        return total * (1 - share) + total * share * self.experts_read(batch)


def _moe(c: dict, params: float) -> tuple[int, int, float]:
    """(experts, experts per token, routed-expert parameters) from a config, or zeros if dense.

    Covers the DeepSeek (n_routed_experts), Mixtral / gpt-oss (num_local_experts) and Qwen MoE
    (num_experts) config styles. Each expert is a gated MLP: 3 x hidden x expert width.
    """
    experts = c.get("n_routed_experts") or c.get("num_local_experts") or c.get("num_experts") or 0
    k = c.get("num_experts_per_tok") or c.get("experts_per_token") or 0
    width = c.get("moe_intermediate_size") or c.get("intermediate_size") or 0
    if not (experts and k and width) or k >= experts:
        return 0, 0, 0.0
    step = c.get("decoder_sparse_step") or c.get("moe_layer_freq") or c.get("interleave_moe_layer_step") or 1
    dense = (c.get("first_k_dense_replace") or 0) + len(c.get("mlp_only_layers") or [])
    # DeepSeek ships a multi-token-prediction layer (num_nextn_predict_layers) in the checkpoint.
    layers = (c["num_hidden_layers"] - dense) // step + (c.get("num_nextn_predict_layers") or 0)
    total = 3 * c["hidden_size"] * width * experts * layers
    if total >= params:  # the parameter count disagrees with the config: treat as dense
        return 0, 0, 0.0
    return experts, k, float(total)


def model_from_config(name: str, cfg: dict, params: float, published_bytes: float | None = None) -> Model:
    """Pull the attention shape out of a Hugging Face config.json."""
    c = cfg.get("text_config") or cfg  # multimodal models nest the language model
    heads = c["num_attention_heads"]
    head_dim = c.get("head_dim") or c["hidden_size"] // heads
    mla = 0
    if c.get("kv_lora_rank"):
        mla = c["kv_lora_rank"] + c.get("qk_rope_head_dim", 0)
    # Only an explicit per-layer list counts: Qwen configs carry a sliding_window value but leave it off.
    sliding = sum(t == "sliding_attention" for t in c.get("layer_types") or [])
    experts, k, expert_params = _moe(c, params)
    return Model(
        name=name,
        params=params,
        layers=c["num_hidden_layers"],
        kv_heads=c.get("num_key_value_heads") or heads,
        head_dim=head_dim,
        mla_dim=mla,
        sliding_layers=sliding,
        window=(c.get("sliding_window") or 0) if sliding else 0,
        published_bytes=published_bytes,
        experts=experts,
        experts_per_token=k,
        expert_params=expert_params,
    )


def _get_json(url: str, token: str | None) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": f"llm-gpu-memory/{__version__}"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def load_model(ref: str, params: float | None = None, revision: str = "main") -> Model:
    """A local config.json path, or a Hugging Face model id."""
    path = Path(ref)
    if path.suffix == ".json" and path.exists():
        if not params:
            raise SystemExit("--params is required with a local config.json")
        return model_from_config(path.stem, json.loads(path.read_text()), params)

    token = os.environ.get("HF_TOKEN")
    try:
        info = _get_json(f"{HF}/api/models/{ref}", token)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{ref}: Hugging Face returned {e.code}; check the model id") from e
    if not params:
        params = (info.get("safetensors") or {}).get("total")
        if not params:
            raise SystemExit(f"{ref}: no safetensors parameter count published; pass --params")
    published = None
    try:
        files = _get_json(f"{HF}/api/models/{ref}/tree/{revision}", token)
        published = sum(f["size"] for f in files if f.get("type") == "file" and f["path"].endswith(".safetensors"))
        published = float(published) or None
    except (urllib.error.HTTPError, KeyError, TypeError):
        pass
    try:
        cfg = _get_json(f"{HF}/{ref}/resolve/{revision}/config.json", token)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            if (shape := known_shape(ref)) is not None:
                print(f"note: {ref} is gated; using its published shape (set HF_TOKEN to read config.json)",
                      file=sys.stderr)
                return model_from_config(ref, shape, float(params), published)
            raise SystemExit(
                f"{ref} is gated: accept its license on huggingface.co and set HF_TOKEN, "
                "or download config.json and pass its path with --params"
            ) from e
        raise
    return model_from_config(ref, cfg, float(params), published)


@dataclass(frozen=True)
class Plan:
    gpus: int
    usable_gb: float
    weights_gb: float
    reserve_gb: float
    kv_budget_gb: float
    max_users: int


@dataclass(frozen=True)
class Speed:
    users: int
    tokens_per_s_per_user: float
    tokens_per_s_total: float


@dataclass(frozen=True)
class Cost:
    usd_per_hour: float
    usd_per_month: float
    usd_per_user_month: float | None
    usd_per_million_tokens: float | None


def plan(
    m: Model,
    gpus: int,
    gpu_gb: float,
    context: int,
    weights_dtype: str = "bf16",
    kv_dtype: str = "bf16",
    utilization: float = 0.90,
    reserve_gb_per_gpu: float = 2.0,
) -> Plan:
    if context <= 0 or gpus <= 0:
        raise ValueError("context and gpus must be positive")
    usable = gpus * gpu_gb * utilization
    weights = m.weight_bytes(weights_dtype) / GB
    reserve = gpus * reserve_gb_per_gpu
    budget = usable - weights - reserve
    per_user = m.kv_bytes(context, kv_dtype) / GB
    users = max(0, math.floor(budget / per_user)) if budget > 0 else 0
    return Plan(gpus, usable, weights, reserve, budget, users)


def speed(
    m: Model,
    gpus: int,
    bandwidth_tbs: float,
    users: int,
    context: int,
    weights_dtype: str = "bf16",
    kv_dtype: str = "bf16",
    efficiency: float = 0.6,
) -> Speed:
    """Decode speed with `users` conversations at full `context`, bandwidth-bound.

    Every decode step streams the weights it needs (for MoE, only the experts the batch is routed
    to) plus every active conversation's KV cache from GPU memory. Prefill and compute limits are
    ignored, so treat this as an upper bound on steady-state generation speed.
    """
    if users <= 0:
        return Speed(0, 0.0, 0.0)
    bytes_per_step = m.weight_bytes_read(weights_dtype, users) + users * m.kv_bytes(context, kv_dtype)
    step_s = bytes_per_step / (gpus * bandwidth_tbs * 1e12 * efficiency)
    return Speed(users, 1 / step_s, users / step_s)


def cost(per_gpu_hour: float, gpus: int, users: int, s: Speed | None, load: float = 1.0) -> Cost:
    hourly = per_gpu_hour * gpus
    per_user = hourly * HOURS_PER_MONTH / users if users else None
    per_m = None
    if s and s.tokens_per_s_total > 0 and load > 0:
        per_m = hourly / (s.tokens_per_s_total * load * 3600) * 1e6
    return Cost(hourly, hourly * HOURS_PER_MONTH, per_user, per_m)


def energy_kwh_per_million(watts: float, gpus: int, s: Speed | None, load: float = 1.0) -> float | None:
    """GPU energy for 1M output tokens at the rated maximum board power (an upper bound for the
    GPUs alone: no CPU, network or cooling). At partial load, idle time is billed to the tokens too."""
    if not s or s.tokens_per_s_total <= 0 or load <= 0:
        return None
    return watts * gpus / (s.tokens_per_s_total * load) * 1e6 / 3.6e6


def smallest_fit(plans: list[Plan], users: int) -> Plan | None:
    return next((p for p in plans if p.max_users >= users), None)


def _fmt(n: float) -> str:
    return f"{n / 1e9:.1f}B" if n >= 1e9 else f"{n / 1e6:.0f}M"


def _money(x: float | None) -> str:
    if x is None:
        return "-"
    return f"${x:,.0f}" if x >= 100 else f"${x:,.2f}"


def print_prices() -> None:
    print(f"On-demand list prices, checked {PRICES_CHECKED} (re-check before quoting):\n")
    print(f"{'GPU':<11}{'provider':<9}{'instance':<19}{'region':<13}{'$/GPU-hour':>11}")
    for o in sorted(PRICES, key=lambda o: (o.gpu, o.per_gpu_hour)):
        print(f"{o.gpu:<11}{o.provider:<9}{o.instance:<19}{o.region:<13}{o.per_gpu_hour:>11.2f}")
    print("\nSources: " + ", ".join(sorted({o.source for o in PRICES})))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="llm-gpu-memory", description=__doc__.split("\n")[0])
    p.add_argument("model", nargs="?", help="Hugging Face model id, or path to a config.json")
    p.add_argument("--context", type=int, default=8192, help="tokens per conversation (default 8192)")
    p.add_argument("--users", type=int, help="concurrent conversations you need; picks the smallest GPU count")
    p.add_argument("--gpu", choices=GPUS, default="H100-80GB")
    p.add_argument("--gpu-gb", type=float, help="custom card memory in GB (overrides --gpu memory)")
    p.add_argument("--weights", choices=[*BYTES, "published"], default="bf16",
                   help="weight precision; 'published' = the checkpoint's real size as shipped on Hugging Face")
    p.add_argument("--kv", choices=BYTES, default="bf16", help="KV cache precision")
    p.add_argument("--utilization", type=float,
                   help="share of GPU memory the engine may use (default 0.90; 0.75 on Macs)")
    p.add_argument("--reserve-gb", type=float, default=2.0, help="per-GPU reserve for activations etc.")
    p.add_argument("--params", type=float, help="parameter count, e.g. 7.6e9 (else read from Hugging Face)")
    p.add_argument("--revision", default="main")
    p.add_argument("--provider", choices=PROVIDERS, help="price from this provider (default: cheapest listed)")
    p.add_argument("--price", type=float, help="your own $ per GPU-hour (overrides the price list)")
    p.add_argument("--efficiency", type=float, default=0.6,
                   help="share of peak memory bandwidth achieved while decoding (default 0.6)")
    p.add_argument("--load", type=float, default=1.0,
                   help="average share of capacity in use, for $/1M tokens (default 1.0 = always full)")
    p.add_argument("--api-price", type=float, help="an API's $ per 1M output tokens, to compare against")
    p.add_argument("--prices", action="store_true", help="list the built-in GPU prices and exit")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)

    if a.prices:
        print_prices()
        return 0
    if not a.model:
        p.error("model is required (or use --prices)")

    m = load_model(a.model, a.params, a.revision)
    spec = GPUS[a.gpu]
    gpu_gb = a.gpu_gb or spec.memory_gb
    gpu_name = f"{a.gpu_gb:g}GB" if a.gpu_gb else a.gpu
    bandwidth = None if a.gpu_gb else spec.bandwidth_tbs
    watts = None if a.gpu_gb else spec.watts
    utilization = a.utilization or (None if a.gpu_gb else spec.usable) or 0.90
    offer = None if a.price else cheapest(a.gpu, a.provider)
    per_gpu_hour = a.price or (offer.per_gpu_hour if offer else None)

    sizes = (1,) if (spec.usable and not a.gpu_gb) else TP_SIZES  # a laptop is one device
    plans = [plan(m, n, gpu_gb, a.context, a.weights, a.kv, utilization, a.reserve_gb) for n in sizes]
    if a.weights == "published" and not m.published_bytes:
        p.error("--weights published needs a Hugging Face model id (the size comes from its file list)")
    per_user_gb = m.kv_bytes(a.context, a.kv) / GB
    fit = smallest_fit(plans, a.users) if a.users else None

    rows = []
    for x in plans:
        u = a.users if (fit is x and a.users) else x.max_users
        s = speed(m, x.gpus, bandwidth, u, a.context, a.weights, a.kv, a.efficiency) if bandwidth and u else None
        c = cost(per_gpu_hour, x.gpus, u, s, a.load) if per_gpu_hour and u else None
        kwh = energy_kwh_per_million(watts, x.gpus, s, a.load) if watts else None
        rows.append((x, u, s, c, kwh))

    if a.json:
        print(json.dumps({
            "model": asdict(m), "gpu": gpu_name, "gpu_gb": gpu_gb, "bandwidth_tbs": bandwidth,
            "watts": watts, "utilization": utilization, "active_params": m.active_params,
            "context": a.context, "weights_dtype": a.weights, "kv_dtype": a.kv,
            "kv_gb_per_conversation": per_user_gb, "users": a.users,
            "recommended_gpus": fit.gpus if fit else None,
            "price": {"usd_per_gpu_hour": per_gpu_hour, "offer": asdict(offer) if offer else None,
                      "checked": PRICES_CHECKED if offer else None},
            "plans": [{**asdict(x), "users_priced": u, "speed": asdict(s) if s else None,
                       "cost": asdict(c) if c else None, "kwh_per_million_tokens": kwh}
                      for x, u, s, c, kwh in rows],
        }, indent=2))
        return 0 if (fit or not a.users) else 2

    attn = f"MLA {m.mla_dim}" if m.mla_dim else f"{m.kv_heads} KV heads x {m.head_dim}"
    if m.sliding_layers:
        attn += f", {m.sliding_layers} layers see only the last {m.window:,} tokens"
    print(f"{m.name}: {_fmt(m.params)} params, {m.layers} layers, {attn}")
    if m.experts:
        print(f"mixture of experts: {m.experts_per_token} of {m.experts} experts per token, "
              f"{_fmt(m.active_params)} active params (all {_fmt(m.params)} must fit in memory)")
    print(f"weights {a.weights}: {plans[0].weights_gb:.1f} GB   "
          f"KV cache {a.kv}: {per_user_gb:.2f} GB per {a.context:,}-token conversation")
    if offer:
        print(f"price: {offer.provider} {offer.instance} {offer.region}, ${offer.per_gpu_hour:.2f}/GPU-hour "
              f"on demand (checked {PRICES_CHECKED})")
    elif per_gpu_hour:
        print(f"price: ${per_gpu_hour:.2f}/GPU-hour (yours)")
    print()
    print(f"{'GPUs':<16}{'KV budget':>10}{'max users':>10}{'priced at':>10}{'tok/s/user':>11}{'$/hour':>9}"
          f"{'$/user/mo':>11}{'$/1M tok':>10}{'kWh/1M':>8}")
    for x, u, s, c, kwh in rows:
        mark = "  <-" if fit is x else ""
        print(f"{x.gpus} x {gpu_name:<12}{x.kv_budget_gb:>10.1f}{x.max_users:>10}{(u or '-'):>10}"
              f"{(f'{s.tokens_per_s_per_user:.0f}' if s else '-'):>11}"
              f"{(_money(c.usd_per_hour) if c else '-'):>9}"
              f"{(_money(c.usd_per_user_month) if c else '-'):>11}"
              f"{(_money(c.usd_per_million_tokens) if c else '-'):>10}"
              f"{(f'{kwh:.2f}' if kwh is not None else '-'):>8}{mark}")
    print(f"\nspeed and cost are for the 'priced at' users, each at {a.context:,} tokens; "
          f"$/1M tok assumes {a.load:.0%} load")
    if watts:
        print(f"kWh/1M = GPU energy per 1M output tokens at {watts:g} W per GPU (rated maximum; "
              "no CPU, network or cooling)")
    if not bandwidth:
        print(f"(no verified bandwidth for {gpu_name}: speed and $/1M tokens not shown)")

    if a.users:
        print()
        if not fit:
            print(f"{a.users} users x {a.context:,} tokens do not fit on {sizes[-1]} x {gpu_name}: "
                  "try --weights int8/int4, --kv fp8, a shorter --context, or more replicas")
            return 2
        _, _, s, c, _ = next(r for r in rows if r[0] is fit)
        print(f"{a.users} users x {a.context:,} tokens: {fit.gpus} x {gpu_name}")
        if c and c.usd_per_million_tokens and a.api_price:
            ratio = c.usd_per_million_tokens / a.api_price
            verdict = "cheaper" if ratio < 1 else "more expensive"
            print(f"self-hosted ${c.usd_per_million_tokens:.2f} vs API ${a.api_price:.2f} per 1M output tokens: "
                  f"{max(ratio, 1 / ratio):.1f}x {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
