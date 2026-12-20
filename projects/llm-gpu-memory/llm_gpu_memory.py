#!/usr/bin/env python3
"""llm-gpu-memory: how many GPUs, and how many concurrent users, for any LLM.

    llm-gpu-memory Qwen/Qwen2.5-7B-Instruct
    llm-gpu-memory meta-llama/Llama-3.1-70B-Instruct --users 32 --context 8192
    llm-gpu-memory ./config.json --params 7.6e9 --gpu L4

Reads the model's shape from Hugging Face (config.json + parameter count), then
answers, for 1/2/4/8 GPUs: how much memory is left for the KV cache, and how many
conversations of the given length fit in it. No dependencies beyond the standard
library. Sizes are decimal GB (10^9 bytes), the unit GPUs are sold in.

Memory model, per deployment of N GPUs (tensor parallel):
    usable    = N x card GB x utilization          (vLLM default utilization: 0.90)
    weights   = parameters x bytes per weight
    reserve   = N x per-GPU reserve                 (activations, CUDA graphs; default 2 GB)
    KV budget = usable - weights - reserve
    max users = KV budget / KV bytes per conversation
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

__version__ = "0.2.0"

GB = 1e9
BYTES = {"fp32": 4.0, "bf16": 2.0, "fp16": 2.0, "fp8": 1.0, "int8": 1.0, "int4": 0.5}
GPUS = {  # memory as sold, decimal GB
    "L4": 24, "A10G": 24, "L40S": 48, "A100-40GB": 40, "A100-80GB": 80,
    "H100-80GB": 80, "H200": 141, "MI300X": 192,
}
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
    return next((v for k, v in KNOWN_SHAPES.items() if key.startswith(f"{k}") or key.startswith(f"meta-{k}")), None)


@dataclass(frozen=True)
class Model:
    name: str
    params: float
    layers: int
    kv_heads: int
    head_dim: int
    mla_dim: int = 0  # DeepSeek-style latent attention: cached width per layer, replaces 2 x kv_heads x head_dim

    def kv_bytes_per_token(self, kv_dtype: str = "bf16") -> float:
        width = self.mla_dim if self.mla_dim else 2 * self.kv_heads * self.head_dim
        return self.layers * width * BYTES[kv_dtype]


@dataclass(frozen=True)
class Plan:
    gpus: int
    usable_gb: float
    weights_gb: float
    reserve_gb: float
    kv_budget_gb: float
    max_users: int


def model_from_config(name: str, cfg: dict, params: float) -> Model:
    """Pull the attention shape out of a Hugging Face config.json."""
    c = cfg.get("text_config") or cfg  # multimodal models nest the language model
    heads = c["num_attention_heads"]
    head_dim = c.get("head_dim") or c["hidden_size"] // heads
    mla = 0
    if c.get("kv_lora_rank"):
        mla = c["kv_lora_rank"] + c.get("qk_rope_head_dim", 0)
    return Model(
        name=name,
        params=params,
        layers=c["num_hidden_layers"],
        kv_heads=c.get("num_key_value_heads") or heads,
        head_dim=head_dim,
        mla_dim=mla,
    )


def _get_json(url: str, token: str | None) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": f"llm-gpu-memory/{__version__}"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (fixed https host)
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
    try:
        cfg = _get_json(f"{HF}/{ref}/resolve/{revision}/config.json", token)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            if (shape := known_shape(ref)) is not None:
                print(f"note: {ref} is gated; using its published shape (set HF_TOKEN to read config.json)",
                      file=sys.stderr)
                return model_from_config(ref, shape, float(params))
            raise SystemExit(
                f"{ref} is gated: accept its license on huggingface.co and set HF_TOKEN, "
                "or download config.json and pass its path with --params"
            ) from e
        raise
    return model_from_config(ref, cfg, float(params))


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
    weights = m.params * BYTES[weights_dtype] / GB
    reserve = gpus * reserve_gb_per_gpu
    budget = usable - weights - reserve
    per_user = m.kv_bytes_per_token(kv_dtype) * context / GB
    users = max(0, math.floor(budget / per_user)) if budget > 0 else 0
    return Plan(gpus, usable, weights, reserve, budget, users)


def smallest_fit(plans: list[Plan], users: int) -> Plan | None:
    return next((p for p in plans if p.max_users >= users), None)


def _fmt(n: float) -> str:
    return f"{n / 1e9:.1f}B" if n >= 1e9 else f"{n / 1e6:.0f}M"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="llm-gpu-memory", description=__doc__.split("\n")[0])
    p.add_argument("model", help="Hugging Face model id, or path to a config.json")
    p.add_argument("--context", type=int, default=8192, help="tokens per conversation (default 8192)")
    p.add_argument("--users", type=int, help="concurrent conversations you need; picks the smallest GPU count")
    p.add_argument("--gpu", choices=GPUS, default="H100-80GB")
    p.add_argument("--gpu-gb", type=float, help="custom card memory in GB (overrides --gpu)")
    p.add_argument("--weights", choices=BYTES, default="bf16", help="weight precision")
    p.add_argument("--kv", choices=BYTES, default="bf16", help="KV cache precision")
    p.add_argument("--utilization", type=float, default=0.90, help="share of GPU memory the engine may use")
    p.add_argument("--reserve-gb", type=float, default=2.0, help="per-GPU reserve for activations etc.")
    p.add_argument("--params", type=float, help="parameter count, e.g. 7.6e9 (else read from Hugging Face)")
    p.add_argument("--revision", default="main")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)

    m = load_model(a.model, a.params, a.revision)
    gpu_gb = a.gpu_gb or GPUS[a.gpu]
    gpu_name = f"{a.gpu_gb:g}GB" if a.gpu_gb else a.gpu
    plans = [plan(m, n, gpu_gb, a.context, a.weights, a.kv, a.utilization, a.reserve_gb) for n in TP_SIZES]
    per_user = m.kv_bytes_per_token(a.kv) * a.context / GB
    fit = smallest_fit(plans, a.users) if a.users else None

    if a.json:
        print(json.dumps({
            "model": asdict(m), "gpu": gpu_name, "gpu_gb": gpu_gb, "context": a.context,
            "weights_dtype": a.weights, "kv_dtype": a.kv, "kv_gb_per_conversation": per_user,
            "plans": [asdict(x) for x in plans], "users": a.users,
            "recommended_gpus": fit.gpus if fit else None,
        }, indent=2))
        return 0 if (fit or not a.users) else 2

    attn = f"MLA {m.mla_dim}" if m.mla_dim else f"{m.kv_heads} KV heads x {m.head_dim}"
    print(f"{m.name}: {_fmt(m.params)} params, {m.layers} layers, {attn}")
    print(f"weights {a.weights}: {plans[0].weights_gb:.1f} GB   "
          f"KV cache {a.kv}: {per_user:.2f} GB per {a.context:,}-token conversation\n")
    print(f"{'GPUs':<16}{'usable':>9}{'weights':>9}{'reserve':>9}{'KV budget':>11}{'max users':>11}")
    for x in plans:
        mark = "  <-" if fit is x else ""
        print(f"{x.gpus} x {gpu_name:<12}{x.usable_gb:>9.1f}{x.weights_gb:>9.1f}{x.reserve_gb:>9.1f}"
              f"{x.kv_budget_gb:>11.1f}{x.max_users:>11}{mark}")
    if a.users:
        print()
        if fit:
            print(f"{a.users} users x {a.context:,} tokens: {fit.gpus} x {gpu_name}")
        else:
            print(f"{a.users} users x {a.context:,} tokens do not fit on 8 x {gpu_name}: "
                  "try --weights int8/int4, --kv fp8, a shorter --context, or more replicas")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
