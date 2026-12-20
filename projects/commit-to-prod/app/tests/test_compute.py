import pytest

from aipulse.compute import PRESETS, ModelShape, estimate


def test_70b_bf16_weights():
    e = estimate(PRESETS["llama-3.1-70b"], precision="bf16", context_tokens=1, concurrent_requests=1)
    # 70.6e9 params x 2 bytes = 131.5 GiB
    assert e.weights_gb == pytest.approx(131.5, abs=0.1)


def test_kv_cache_one_8k_conversation_on_70b():
    # 2 x 80 layers x 8 kv heads x 128 dim x 2 bytes x 8192 tokens = 2.5 GiB
    e = estimate(PRESETS["llama-3.1-70b"], context_tokens=8192, concurrent_requests=1)
    assert e.kv_cache_gb == pytest.approx(2.5, abs=0.01)


def test_int4_halves_int8():
    shape = ModelShape(10, 10, 8, 128)
    a = estimate(shape, precision="int8", context_tokens=1, concurrent_requests=1)
    b = estimate(shape, precision="int4", context_tokens=1, concurrent_requests=1)
    assert b.weights_gb == pytest.approx(a.weights_gb / 2, abs=0.01)


def test_gpus_needed_rounds_up():
    # 131.5 weights + 20 KV (8 x 8k) + 10% = 166.7 GB -> 3 x 80 GB cards
    e = estimate(PRESETS["llama-3.1-70b"], gpu="H100-80GB")
    assert e.total_gb == pytest.approx(166.65, abs=0.1)
    assert e.gpus_needed == 3
    assert not e.fits_on_one_gpu


def test_small_model_fits_on_one_card():
    e = estimate(PRESETS["llama-3.1-8b"], precision="int4", gpu="L4", concurrent_requests=1)
    assert e.fits_on_one_gpu


@pytest.mark.parametrize("kwargs", [{"precision": "fp2"}, {"gpu": "Z9"}, {"context_tokens": 0}])
def test_rejects_bad_input(kwargs):
    with pytest.raises(ValueError):
        estimate(PRESETS["mistral-7b"], **kwargs)
