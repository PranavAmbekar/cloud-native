import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import llm_slo as s


@pytest.fixture
def mock():
    """A fast mock engine: batch of 4, ~16 tokens per answer."""
    def start(**kw):
        engine = s.MockEngine(**{"batch": 4, "step_ms": 5, "per_seq_ms": 1, "prefill_ms": 5, "tokens": 16, **kw})
        srv = s.serve_mock(0, engine)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}/v1"
    servers = []
    yield start
    for srv in servers:
        srv.shutdown()


def test_percentile_matches_numpy_linear():
    xs = [1, 2, 3, 4, 10]
    assert s.percentile(xs, 0.5) == 3
    assert s.percentile(xs, 0.95) == pytest.approx(8.8)
    assert s.percentile([], 0.5) is None
    assert s.percentile([7], 0.95) == 7


def test_parse_sse_lines():
    assert s.parse_sse_line(b'data: {"a": 1}\n') == {"a": 1}
    assert s.parse_sse_line(b"data: [DONE]\n") is None
    assert s.parse_sse_line(b": keep-alive\n") is None
    assert s.parse_sse_line(b"\n") is None


def test_reasoning_tokens_count_as_output():
    assert s._has_text({"choices": [{"delta": {"reasoning_content": "hmm"}}]})
    assert not s._has_text({"choices": [{"delta": {"role": "assistant"}}]})


def test_prompts_differ_per_request_and_are_reproducible():
    assert s.prompt(50, 1) == s.prompt(50, 1)
    assert s.prompt(50, 1) != s.prompt(50, 2)
    assert len(s.prompt(50, 1).split(": ", 1)[1].split()) == 50


def test_one_request_is_timed(mock):
    r = s.stream_request(mock(), "m", "hi", 16, None, 10)
    assert r.ok and r.output_tokens == 16
    assert 0 < r.ttft < r.latency
    assert r.tpot == pytest.approx(0.006, abs=0.004)  # 5 ms step + 1 ms x 1 running


def test_http_errors_are_counted_not_raised(mock):
    r = s.stream_request(mock(fail_every=1), "m", "hi", 16, None, 10)
    assert not r.ok and r.error == "HTTP 503"
    r = s.stream_request("http://127.0.0.1:9/v1", "m", "hi", 16, None, 2)
    assert not r.ok and r.error.startswith("URLError")


def test_summary_pass_and_fail():
    ok = [s.Result(True, 0.1, 0.02, 1.0, 50) for _ in range(19)] + [s.Result(False, error="HTTP 500")]
    lvl = s.summarise(4, ok, 2.0, slo_ttft=0.5, slo_tpot=0.05, max_errors=0.1)
    assert lvl.passed and lvl.errors == 1 and lvl.output_tokens_per_s == 19 * 50 / 2
    assert lvl.goodput == 0.95 and lvl.tokens_per_s_per_user == pytest.approx(50)
    assert lvl.error_kinds == {"HTTP 500": 1}
    assert not s.summarise(4, ok, 2.0, 0.5, 0.05, max_errors=0.01).passed  # 5% errors > 1%
    assert not s.summarise(4, ok, 2.0, 0.05, 0.05, 0.1).passed  # TTFT over


def test_best_needs_every_lower_level_to_pass():
    def lv(c, ok):
        return s.Level(c, 8, 0, 1, 0, 0, 0, 0, 0, None, 1, ok)
    assert s.best([lv(1, True), lv(2, True), lv(4, False), lv(8, True)]).concurrency == 2
    assert s.best([lv(1, False), lv(2, True)]) is None


def test_sweep_finds_the_queueing_knee(mock):
    # batch 4: at 8 users half the requests queue behind a full answer, so TTFT jumps
    url = mock()
    def send(i):
        return s.stream_request(url, "m", s.prompt(10, i), 16, None, 10)
    levels = s.sweep(send, [1, 2, 4, 8, 16], 2, slo_ttft=0.06, slo_tpot=0.05, max_errors=0)
    by = {x.concurrency: x for x in levels}
    assert by[4].passed and not by[8].passed
    assert by[8].ttft_p95 > 3 * by[4].ttft_p95
    assert s.best(levels).concurrency == 4
    assert len(levels) == 5 or not levels[-1].passed


def test_cli_gate_exit_codes(mock, capsys):
    url = mock()
    args = ["sweep", url, "--model", "m", "--concurrency", "1,4,8", "--requests-per-user", "2",
            "--max-tokens", "16", "--slo-ttft", "0.06", "--slo-tpot", "0.05", "--warmup", "0", "--json"]
    assert s.main([*args, "--require", "4"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["max_users_within_slo"] == 4 and out["passed"]
    assert s.main([*args, "--require", "8"]) == 2


def test_cli_text_output(mock, capsys):
    s.main(["sweep", mock(), "--model", "m", "--concurrency", "1,2", "--max-tokens", "8", "--warmup", "1"])
    out = capsys.readouterr().out
    assert "max users within SLO: 2" in out and "TTFT p95" in out


def test_api_key_is_read_from_the_environment_only(monkeypatch, mock):
    seen = {}
    real = s.urllib.request.urlopen
    def spy(req, timeout):
        seen["auth"] = req.get_header("Authorization")
        return real(req, timeout=timeout)
    monkeypatch.setattr(s.urllib.request, "urlopen", spy)
    monkeypatch.setenv("MY_KEY", "test-key")
    s.main(["sweep", mock(), "--model", "m", "--concurrency", "1", "--max-tokens", "4", "--warmup", "0",
            "--api-key-env", "MY_KEY", "--json"])
    assert seen["auth"] == "Bearer test-key"


def test_each_run_gets_fresh_prompts_unless_seeded(monkeypatch, mock, capsys):
    sent = []
    real = s.stream_request
    def spy(url, model, text, *a, **k):
        sent.append(text)
        return real(url, model, text, *a, **k)
    monkeypatch.setattr(s, "stream_request", spy)
    url = mock()
    base = ["sweep", url, "--model", "m", "--concurrency", "1", "--max-tokens", "2", "--warmup", "0", "--json"]
    for args in (base, base, [*base, "--seed", "7"], [*base, "--seed", "7"]):
        s.main(args)
    capsys.readouterr()
    runs = [sent[i * 8:(i + 1) * 8] for i in range(4)]
    assert runs[0] != runs[1]  # a rerun must not hit the engine's prefix cache
    assert runs[2] == runs[3]


def test_timing_starts_when_the_request_was_due(mock):
    url = mock()
    late = s.time.perf_counter() - 0.5  # the request was due half a second ago
    r = s.stream_request(url, "m", "hi", 4, None, 10, due=late)
    assert r.ok and r.ttft >= 0.5


def test_open_loop_sends_at_the_offered_rate(mock):
    url = mock(batch=64)
    def send(i, due):
        return s.stream_request(url, "m", s.prompt(5, i), 4, None, 10, due=due)
    results, secs = s.run_open(send, rate=40, requests=80, seed=1)
    assert len(results) == 80 and all(r.ok for r in results)
    assert 1.0 < secs < 4.5  # 80 requests at 40/s is about 2 s, plus the last answers


def test_open_loop_past_capacity_queues(mock):
    # batch 2, each answer ~16 tokens x ~7 ms + prefill: about 17 answers/s at most.
    # 4/s is comfortable; 30/s queues without limit.
    url = mock(batch=2)
    def send(i, due):
        return s.stream_request(url, "m", s.prompt(5, i), 16, None, 30, due=due)
    levels = s.sweep_open(send, [4, 30], 3, slo_ttft=0.3, slo_tpot=0.05, max_errors=0, seed=3)
    assert levels[0].passed and not levels[1].passed
    assert levels[1].ttft_p95 > 5 * levels[0].ttft_p95
    assert levels[1].achieved_rate < 0.8 * 30  # the server can't keep up with what was offered
    assert s.best(levels).rate == 4


def test_cli_open_loop_json_and_gate(mock, capsys):
    url = mock(batch=64)
    args = ["sweep", url, "--model", "m", "--rates", "5,10", "--seconds-per-level", "2", "--max-tokens", "4",
            "--warmup", "0", "--slo-ttft", "1", "--json"]
    assert s.main([*args, "--require", "10"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "open" and out["max_rate_within_slo"] == 10
    assert [lvl["rate"] for lvl in out["levels"]] == [5, 10]
    assert s.main([*args, "--require", "20"]) == 2


def test_le_matcher_covers_python_and_prometheus3_label_forms():
    assert s.le_matcher(1.0) == "1|1.0"  # prometheus_client writes "1.0"; Prometheus 3 stores "1"
    assert s.le_matcher(2.5) == "2.5"
    assert s.le_matcher(0.1) == "0.1"


def test_rules_reject_targets_off_the_vllm_buckets():
    with pytest.raises(ValueError, match="nearby: 0.5, 0.75, 1, 2.5, 5, 7.5"):
        s.slo_rules(2.0, 0.1, 0.99)
    with pytest.raises(ValueError, match="--tpot"):
        s.slo_rules(2.5, 0.09, 0.99)
    with pytest.raises(ValueError, match="objective"):
        s.slo_rules(2.5, 0.1, 99)


def test_rules_thresholds_and_selector():
    text = s.slo_rules(1.0, 0.05, 0.995, selector='namespace="llm"', label="service")
    assert 'vllm:time_to_first_token_seconds_bucket{namespace="llm",le=~"1|1.0"}[1h]' in text
    assert 'vllm:request_time_per_output_token_seconds_count{namespace="llm"}[5m]' in text
    assert "sum by (service)" in text and "$labels.service" in text
    assert "> 0.072" in text  # 14.4 x 0.5% budget
    assert "> 0.03\n" in text  # 6 x 0.5%
    assert text.count("- alert:") == 6 and text.count("- record:") == 10


def test_committed_rules_match_the_generator():
    committed = (Path(__file__).resolve().parents[1] / "prometheus" / "vllm-slo-rules.yml").read_text()
    assert committed == s.slo_rules(2.5, 0.1, 0.99)


def test_cli_rules(capsys):
    assert s.main(["rules", "--ttft", "5", "--tpot", "0.2"]) == 0
    assert 'le=~"5|5.0"' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        s.main(["rules", "--ttft", "3"])
