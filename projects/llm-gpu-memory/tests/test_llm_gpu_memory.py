import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import llm_gpu_memory as g  # noqa: E402

CONFIGS = Path(__file__).parent / "configs"  # real config.json files from Hugging Face


def cfg(name):
    return json.loads((CONFIGS / f"{name}.json").read_text())


LLAMA70 = g.model_from_config("llama-3.1-70b", g.KNOWN_SHAPES["llama-3.1-70b"], 70.55e9)


def test_llama70_kv_per_token():
    # 80 layers x 2 (K,V) x 8 KV heads x 128 dim x 2 bytes
    assert LLAMA70.kv_bytes_per_token() == 327_680


def test_qwen_gqa_shape_from_real_config():
    m = g.model_from_config("qwen", cfg("qwen2.5-7b"), 7.62e9)
    assert (m.layers, m.kv_heads, m.head_dim) == (28, 4, 128)
    assert m.kv_bytes_per_token() == 28 * 2 * 4 * 128 * 2


def test_deepseek_uses_compressed_latent_cache_not_128_heads():
    m = g.model_from_config("dsv3", cfg("deepseek-v3"), 684.5e9)
    assert m.mla_dim == 512 + 64
    assert m.kv_bytes_per_token() == 61 * 576 * 2
    naive = 61 * 2 * 128 * 128 * 2  # what you get if you trust num_key_value_heads
    assert naive / m.kv_bytes_per_token() > 50


def test_multimodal_config_reads_text_config():
    nested = {"vision_config": {}, "text_config": g.KNOWN_SHAPES["llama-3.1-8b"]}
    assert g.model_from_config("mm", nested, 8e9).layers == 32


def test_70b_bf16_on_two_h100s_leaves_nothing_for_users():
    p = g.plan(LLAMA70, gpus=2, gpu_gb=80, context=8192)
    assert p.weights_gb == pytest.approx(141.1, abs=0.05)
    assert p.kv_budget_gb < 0
    assert p.max_users == 0


def test_70b_bf16_on_four_h100s():
    p = g.plan(LLAMA70, gpus=4, gpu_gb=80, context=8192)
    assert p.max_users == 51


def test_fp8_kv_doubles_capacity_roughly():
    a = g.plan(LLAMA70, 4, 80, 8192, kv_dtype="bf16").max_users
    b = g.plan(LLAMA70, 4, 80, 8192, kv_dtype="fp8").max_users
    assert b in (2 * a, 2 * a + 1)


def test_smallest_fit_picks_fewest_gpus():
    plans = [g.plan(LLAMA70, n, 80, 8192) for n in g.TP_SIZES]
    assert g.smallest_fit(plans, 8).gpus == 4
    assert g.smallest_fit(plans, 100).gpus == 8
    assert g.smallest_fit(plans, 10_000) is None


@pytest.mark.parametrize("ref", ["meta-llama/Llama-3.1-70B-Instruct", "meta-llama/Meta-Llama-3.1-70B", "Llama-3.3-70B-Instruct"])
def test_known_shape_matches_gated_llama_ids(ref):
    assert g.known_shape(ref)["num_hidden_layers"] == 80


def test_cli_local_config_json(capsys):
    rc = g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--users", "64", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["recommended_gpus"] == 1


def test_cli_exit_2_when_it_cannot_fit(capsys):
    rc = g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu", "L4", "--users", "100000"])
    assert rc == 2
    assert "do not fit" in capsys.readouterr().out


def test_rejects_bad_input():
    with pytest.raises(ValueError):
        g.plan(LLAMA70, gpus=0, gpu_gb=80, context=8192)
