import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import llm_gpu_memory as g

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


# --- speed and cost (v0.3) ---


def test_price_list_is_fresh():
    """Fails CI when prices are over 120 days old, so nobody quotes stale numbers."""
    age = (dt.date.today() - dt.date.fromisoformat(g.PRICES_CHECKED)).days
    assert age <= 120, f"GPU prices checked {g.PRICES_CHECKED}; re-check every source and update"


def test_every_offer_has_a_known_gpu_and_source():
    for o in g.PRICES:
        assert o.gpu in g.GPUS and o.source and o.gpus >= 1 and o.usd_per_hour > 0


def test_per_gpu_hour_and_cheapest():
    assert g.cheapest("H100-80GB", "aws").per_gpu_hour == pytest.approx(6.88)
    assert g.cheapest("H100-80GB").provider == "lambda"
    assert g.cheapest("MI300X") is None


def test_speed_is_bandwidth_bound():
    # 4 x H100, 32 users at 8K: (141.1 GB weights + 85.9 GB KV) / (4 x 3.35 TB/s x 0.6) = 28 ms per step
    s = g.speed(LLAMA70, gpus=4, bandwidth_tbs=3.35, users=32, context=8192)
    assert s.tokens_per_s_per_user == pytest.approx(35.4, abs=0.2)
    assert s.tokens_per_s_total == pytest.approx(32 * s.tokens_per_s_per_user)


def test_more_users_slow_each_user_but_raise_total():
    few = g.speed(LLAMA70, 8, 3.35, 8, 8192)
    many = g.speed(LLAMA70, 8, 3.35, 156, 8192)
    assert many.tokens_per_s_per_user < few.tokens_per_s_per_user
    assert many.tokens_per_s_total > few.tokens_per_s_total


def test_cost_per_user_and_per_million_tokens():
    s = g.speed(LLAMA70, 4, 3.35, 32, 8192)
    c = g.cost(6.88, 4, 32, s)
    assert c.usd_per_hour == pytest.approx(27.52)
    assert c.usd_per_user_month == pytest.approx(27.52 * 730 / 32)
    assert c.usd_per_million_tokens == pytest.approx(27.52 / (s.tokens_per_s_total * 3600) * 1e6)
    half = g.cost(6.88, 4, 32, s, load=0.5)
    assert half.usd_per_million_tokens == pytest.approx(2 * c.usd_per_million_tokens)


def test_cli_prices_lists_sources(capsys):
    assert g.main(["--prices"]) == 0
    out = capsys.readouterr().out
    assert "p5.48xlarge" in out and "prices.azure.com" in out


def test_cli_json_includes_cost_and_dated_price(capsys):
    rc = g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu", "L4", "--provider", "aws",
                 "--users", "16", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["recommended_gpus"] == 2
    assert out["price"]["checked"] == g.PRICES_CHECKED
    row = next(r for r in out["plans"] if r["gpus"] == 2)
    assert row["users_priced"] == 16 and row["cost"]["usd_per_million_tokens"] > 0


def test_cli_api_comparison(capsys):
    g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu", "L4", "--users", "16",
            "--api-price", "0.04"])
    assert "per 1M output tokens" in capsys.readouterr().out


def test_custom_gpu_size_hides_speed(capsys):
    g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu-gb", "32", "--price", "1.0"])
    assert "no verified bandwidth" in capsys.readouterr().out


def test_sliding_window_layers_cap_their_cache():
    # gpt-oss-120b: 18 of 36 layers attend only to the last 128 tokens (real config.json)
    m = g.model_from_config("gpt-oss-120b", cfg("gpt-oss-120b"), 116.8e9)
    assert (m.layers, m.sliding_layers, m.window) == (36, 18, 128)
    per_layer_token = 2 * 8 * 64 * 2
    assert m.kv_bytes(8192) == per_layer_token * (18 * 8192 + 18 * 128)
    assert m.kv_bytes(100) == m.kv_bytes_per_token() * 100  # shorter than the window: every layer counts
    assert m.kv_bytes(8192) < 0.51 * m.kv_bytes_per_token() * 8192


def test_qwen_sliding_window_value_alone_is_ignored():
    c = {**cfg("qwen2.5-7b"), "sliding_window": 4096}
    assert g.model_from_config("qwen", c, 7.62e9).sliding_layers == 0


def test_published_weights_use_the_shipped_size():
    m = g.model_from_config("gpt-oss-120b", cfg("gpt-oss-120b"), 116.8e9, published_bytes=65.25e9)
    assert g.plan(m, 1, 80, 8192, weights_dtype="published").weights_gb == 65.25
    assert g.plan(m, 1, 80, 8192, weights_dtype="bf16").weights_gb == 116.8e9 * 2 / 1e9
    with pytest.raises(ValueError):
        g.model_from_config("x", cfg("qwen2.5-7b"), 7.62e9).weight_bytes("published")


@pytest.mark.parametrize("name,params,published_active,tolerance", [
    ("mixtral-8x7b", 46.70e9, 12.9e9, 0.01),  # Mistral: "12.9B active parameters"
    ("qwen3-30b-a3b", 30.53e9, 3.3e9, 0.03),  # Qwen: "3.3B activated"
    ("gpt-oss-120b", 116.83e9, 5.1e9, 0.15),  # OpenAI's 5.1B leaves out the 0.58B output embedding
    ("deepseek-v3", 684.49e9, 37e9, 0.10),  # checkpoint includes the multi-token-prediction layer
])
def test_active_params_match_the_model_cards(name, params, published_active, tolerance):
    m = g.model_from_config(name, cfg(name), params)
    assert abs(m.active_params - published_active) / published_active < tolerance


def test_dense_model_has_no_experts():
    m = g.model_from_config("q", cfg("qwen2.5-7b"), 7.62e9)
    assert (m.experts, m.active_params, m.experts_read(64)) == (0, 7.62e9, 1.0)
    assert m.weight_bytes_read("bf16", 64) == m.weight_bytes("bf16")


def test_moe_batch_reads_more_experts():
    m = g.model_from_config("mixtral", cfg("mixtral-8x7b"), 46.70e9)
    assert (m.experts, m.experts_per_token) == (8, 2)
    assert m.experts_read(1) == 0.25
    assert m.experts_read(32) > 0.999
    one = m.weight_bytes_read("bf16", 1)
    assert abs(one - m.active_params * 2) < 1e3  # one token reads exactly its active parameters
    assert m.weight_bytes_read("bf16", 32) > 0.99 * m.weight_bytes("bf16")


def test_moe_one_user_is_faster_than_a_dense_model_of_the_same_size():
    moe = g.model_from_config("mixtral", cfg("mixtral-8x7b"), 46.70e9)
    dense = g.Model("dense", 46.70e9, moe.layers, moe.kv_heads, moe.head_dim)
    fast = g.speed(moe, 2, 3.35, 1, 8192).tokens_per_s_per_user
    slow = g.speed(dense, 2, 3.35, 1, 8192).tokens_per_s_per_user
    assert fast > 3 * slow
    # with a full batch the advantage is gone
    assert g.speed(moe, 2, 3.35, 32, 8192).tokens_per_s_per_user < 1.01 * g.speed(dense, 2, 3.35, 32, 8192).tokens_per_s_per_user


def test_inconsistent_expert_count_falls_back_to_dense():
    assert g.model_from_config("x", cfg("mixtral-8x7b"), 7e9).experts == 0


def test_energy_per_million_tokens():
    s = g.Speed(10, 100.0, 1000.0)  # 1000 tokens/s in total
    # 2 GPUs x 700 W for 1000 s = 1.4 MJ = 0.389 kWh
    assert abs(g.energy_kwh_per_million(700, 2, s) - 1400 * 1000 / 3.6e6) < 1e-12
    assert g.energy_kwh_per_million(700, 2, s, load=0.5) == 2 * g.energy_kwh_per_million(700, 2, s)
    assert g.energy_kwh_per_million(700, 2, None) is None


def test_mac_defaults_to_its_gpu_memory_share(capsys):
    g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu", "M5-Max-128GB", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert out["utilization"] == 0.75
    assert out["plans"][0]["usable_gb"] == 128 * 0.75
    assert out["plans"][0]["cost"] is None  # nothing to rent
    assert len(out["plans"]) == 1  # one laptop, no tensor parallelism
    g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu", "M5-Max-128GB",
            "--utilization", "0.9", "--json"])
    assert json.loads(capsys.readouterr().out)["utilization"] == 0.9


def test_cards_without_published_bandwidth_show_no_speed(capsys):
    g.main([str(CONFIGS / "qwen2.5-7b.json"), "--params", "7.62e9", "--gpu", "RTX-4090", "--weights", "int8"])
    assert "no verified bandwidth for RTX-4090" in capsys.readouterr().out
