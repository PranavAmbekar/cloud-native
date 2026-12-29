"""Run the Python CLI on fixed cases and write golden.json for the JavaScript parity test."""

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_gpu_memory as g

CONFIGS = HERE.parent / "tests" / "configs"
MODELS = {
    "qwen2.5-7b": (json.loads((CONFIGS / "qwen2.5-7b.json").read_text()), 7.62e9),
    "deepseek-v3": (json.loads((CONFIGS / "deepseek-v3.json").read_text()), 684.5e9),
    "llama-3.1-70b": (g.KNOWN_SHAPES["llama-3.1-70b"], 70.55e9),
    "gpt-oss-120b": (json.loads((CONFIGS / "gpt-oss-120b.json").read_text()), 116.83e9),
    "mixtral-8x7b": (json.loads((CONFIGS / "mixtral-8x7b.json").read_text()), 46.70e9),
    "qwen3-30b-a3b": (json.loads((CONFIGS / "qwen3-30b-a3b.json").read_text()), 30.53e9),
}
# Checkpoint sizes as shipped (sum of safetensors files on Hugging Face), for --weights published.
PUBLISHED = {"gpt-oss-120b": 65.25e9, "deepseek-v3": 688.6e9}
# (model, CLI flags, matching options for calc.js analyse())
CASES = [
    ("qwen2.5-7b", [], {}),
    ("qwen2.5-7b", ["--users", "64", "--gpu", "L4"], {"users": 64, "gpu": "L4"}),
    ("llama-3.1-70b", ["--users", "32"], {"users": 32}),
    ("llama-3.1-70b", ["--users", "32", "--weights", "fp8", "--provider", "lambda", "--load", "0.3"],
     {"users": 32, "weights": "fp8", "provider": "lambda", "load": 0.3}),
    ("llama-3.1-70b", ["--gpu", "H200", "--kv", "fp8", "--context", "32768"],
     {"gpu": "H200", "kv": "fp8", "context": 32768}),
    ("llama-3.1-70b", ["--gpu", "A100-40GB"], {"gpu": "A100-40GB"}),
    ("deepseek-v3", ["--gpu", "H200", "--weights", "fp8", "--price", "3.5"],
     {"gpu": "H200", "weights": "fp8", "price": 3.5}),
    ("gpt-oss-120b", ["--users", "100", "--weights", "published"], {"users": 100, "weights": "published"}),
    ("gpt-oss-120b", ["--context", "64", "--weights", "int4"],
     {"context": 64, "weights": "int4"}),
    ("deepseek-v3", ["--gpu", "H200", "--users", "50", "--weights", "published"],
     {"gpu": "H200", "users": 50, "weights": "published"}),
    ("mixtral-8x7b", ["--users", "1"], {"users": 1}),
    ("mixtral-8x7b", ["--users", "32", "--load", "0.5"], {"users": 32, "load": 0.5}),
    ("qwen3-30b-a3b", ["--gpu", "M5-Max-128GB", "--weights", "int4"], {"gpu": "M5-Max-128GB", "weights": "int4"}),
    ("qwen3-30b-a3b", ["--gpu", "RTX-5090", "--weights", "int4", "--utilization", "0.8"],
     {"gpu": "RTX-5090", "weights": "int4", "utilization": 0.8}),
    ("qwen2.5-7b", ["--gpu", "RTX-4090", "--weights", "int8"], {"gpu": "RTX-4090", "weights": "int8"}),
    ("qwen2.5-7b", ["--gpu", "M5-Pro-64GB", "--users", "4"], {"gpu": "M5-Pro-64GB", "users": 4}),
]

real_load = g.load_model


def load_with_published(ref, params=None, revision="main"):
    # Local config files have no Hugging Face file list, so supply the shipped size here.
    m = real_load(ref, params, revision)
    return g.Model(**{**m.__dict__, "published_bytes": PUBLISHED.get(Path(ref).stem)})


g.load_model = load_with_published
out = []
with tempfile.TemporaryDirectory() as d:
    for name, flags, opts in CASES:
        cfg, params = MODELS[name]
        path = Path(d) / f"{name}.json"
        path.write_text(json.dumps(cfg))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            g.main([str(path), "--params", str(params), "--json", *flags])
        out.append({"model": name, "config": cfg, "params": params, "published": PUBLISHED.get(name),
                    "options": opts,
                    "expected": json.loads(buf.getvalue())})
(HERE / "golden.json").write_text(json.dumps(out, indent=1) + "\n")
print(f"{len(out)} cases")
