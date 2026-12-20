"""GPU memory estimator for serving a large language model.

The maths is deliberately simple so readers can check it by hand:

    weights   = parameters x bytes_per_parameter
    kv_cache  = 2 (K and V) x layers x kv_heads x head_dim x 2 bytes x tokens_in_flight
    overhead  = activations, CUDA context, fragmentation (a flat percentage)

It is a planning estimate, not a capacity guarantee.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

BYTES_PER_PARAM = {
    "fp32": 4.0,
    "fp16": 2.0,
    "bf16": 2.0,
    "fp8": 1.0,
    "int8": 1.0,
    "int4": 0.5,
}

# Memory per card in GB (vendor figures).
GPUS = {
    "T4": 16,
    "L4": 24,
    "A10G": 24,
    "L40S": 48,
    "A100-40GB": 40,
    "A100-80GB": 80,
    "H100-80GB": 80,
    "H200-141GB": 141,
}

GB = 1024**3


@dataclass(frozen=True)
class ModelShape:
    params_billion: float
    layers: int
    kv_heads: int
    head_dim: int


# Public, well-documented open-weight architectures used as presets.
PRESETS = {
    "llama-3.1-8b": ModelShape(params_billion=8.0, layers=32, kv_heads=8, head_dim=128),
    "llama-3.1-70b": ModelShape(params_billion=70.6, layers=80, kv_heads=8, head_dim=128),
    "mistral-7b": ModelShape(params_billion=7.2, layers=32, kv_heads=8, head_dim=128),
    "qwen2.5-32b": ModelShape(params_billion=32.8, layers=64, kv_heads=8, head_dim=128),
}


@dataclass(frozen=True)
class Estimate:
    weights_gb: float
    kv_cache_gb: float
    overhead_gb: float
    total_gb: float
    gpu: str
    gpu_memory_gb: int
    gpus_needed: int
    fits_on_one_gpu: bool

    def to_dict(self) -> dict:
        return asdict(self)


def estimate(
    shape: ModelShape,
    precision: str = "bf16",
    context_tokens: int = 8192,
    concurrent_requests: int = 8,
    gpu: str = "H100-80GB",
    overhead_pct: float = 10.0,
) -> Estimate:
    if precision not in BYTES_PER_PARAM:
        raise ValueError(f"unknown precision {precision!r}")
    if gpu not in GPUS:
        raise ValueError(f"unknown gpu {gpu!r}")
    if context_tokens <= 0 or concurrent_requests <= 0:
        raise ValueError("context_tokens and concurrent_requests must be positive")

    weights = shape.params_billion * 1e9 * BYTES_PER_PARAM[precision]

    # The KV cache usually stays 16-bit even when the weights are quantized.
    kv_bytes = 2.0
    tokens_in_flight = context_tokens * concurrent_requests
    kv_cache = 2 * shape.layers * shape.kv_heads * shape.head_dim * kv_bytes * tokens_in_flight

    overhead = (weights + kv_cache) * overhead_pct / 100.0
    total = weights + kv_cache + overhead

    card = GPUS[gpu]
    needed = max(1, math.ceil(total / (card * GB)))

    return Estimate(
        weights_gb=round(weights / GB, 2),
        kv_cache_gb=round(kv_cache / GB, 2),
        overhead_gb=round(overhead / GB, 2),
        total_gb=round(total / GB, 2),
        gpu=gpu,
        gpu_memory_gb=card,
        gpus_needed=needed,
        fits_on_one_gpu=needed == 1,
    )
