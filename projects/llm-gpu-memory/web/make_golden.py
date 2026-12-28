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
}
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
]

out = []
with tempfile.TemporaryDirectory() as d:
    for name, flags, opts in CASES:
        cfg, params = MODELS[name]
        path = Path(d) / f"{name}.json"
        path.write_text(json.dumps(cfg))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            g.main([str(path), "--params", str(params), "--json", *flags])
        out.append({"model": name, "config": cfg, "params": params, "options": opts,
                    "expected": json.loads(buf.getvalue())})
(HERE / "golden.json").write_text(json.dumps(out, indent=1) + "\n")
print(f"{len(out)} cases")
