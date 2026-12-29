#!/usr/bin/env python3
"""llm-slo: how many users can your LLM endpoint serve within its latency SLO?

    llm-slo sweep http://localhost:8000/v1 --model Qwen/Qwen2.5-7B-Instruct
    llm-slo sweep http://localhost:11434/v1 --model qwen2.5:0.5b --concurrency 1,2,4,8 --slo-ttft 1 --slo-tpot 0.1
    llm-slo sweep $URL --model m --require 16      # exit 2 if 16 users miss the SLO: a CI gate
    llm-slo sweep $URL --model m --rates 0.5,1,2   # open loop: requests arrive at random, like real traffic
    llm-slo mock --port 8000                       # a fake engine to try it without a GPU
    llm-slo rules --ttft 2.5 --tpot 0.1 > slo.yml  # Prometheus burn-rate alerts for a vLLM deployment

Works with any OpenAI-compatible chat endpoint (vLLM, SGLang, TGI, Ollama, llama.cpp server,
LM Studio, hosted APIs). For each concurrency level it streams real requests and measures:

    TTFT   time to first token: how long the user stares at a blank screen
    TPOT   time per output token after the first: how fast the answer types itself out
    goodput  share of requests that met both SLOs on their own

A level passes when p95 TTFT and p95 TPOT are within the SLO and errors stay under --max-errors.
The answer is the highest passing concurrency (or request rate). Standard library only.

Two kinds of load:
    closed loop (--concurrency)  N users, each sends the next request when the last one ends
    open loop (--rates)          requests arrive at random (Poisson) at R per second, whether or not
                                 the server keeps up; timed from when each request was due, so a
                                 backed-up client can't hide the wait (coordinated omission)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__version__ = "0.3.0"

WORDS = ("system", "cluster", "latency", "token", "memory", "request", "cache", "budget", "scale", "queue",
         "model", "user", "answer", "network", "storage", "replica", "region", "index", "schema", "metric",
         "alert", "graph", "policy", "deploy", "rollback")


@dataclass
class Result:
    ok: bool
    ttft: float | None = None  # seconds to the first content token
    tpot: float | None = None  # seconds per output token after the first
    latency: float | None = None  # seconds for the whole response
    output_tokens: int = 0
    error: str | None = None


def prompt(words: int, seed: int) -> str:
    """A synthetic prompt of `words` words, different per request so prefix caching can't hide the cost.
    The sweep adds a random per-run seed: a rerun with the same prompts would hit the engine's cache."""
    rnd = random.Random(seed)
    body = " ".join(rnd.choice(WORDS) for _ in range(max(words, 1)))
    return f"Request {seed}. Summarise these notes in a long paragraph: {body}"


def parse_sse_line(line: bytes) -> dict | None:
    """One line of a streamed response: the JSON of a `data:` line, None for anything else or [DONE]."""
    s = line.decode("utf-8", "replace").strip()
    if not s.startswith("data:"):
        return None
    payload = s[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    return json.loads(payload)


def _has_text(chunk: dict) -> bool:
    for c in chunk.get("choices") or []:
        d = c.get("delta") or {}
        # reasoning models stream their thinking first: it is still output the user waits through
        if d.get("content") or d.get("reasoning_content") or d.get("reasoning"):
            return True
    return False


def stream_request(base_url: str, model: str, text: str, max_tokens: int, api_key: str | None,
                   timeout: float, clock=time.perf_counter, due: float | None = None) -> Result:
    """Send one streaming chat completion and time it, from `due` (a clock() value) if given."""
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }).encode()
    req = urllib.request.Request(f"{base_url.rstrip('/')}/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": f"llm-slo/{__version__}"})
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    start = clock() if due is None else due
    first = last = None
    chunks = 0
    usage_tokens = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for line in resp:
                chunk = parse_sse_line(line)
                if chunk is None:
                    continue
                if chunk.get("usage") and chunk["usage"].get("completion_tokens") is not None:
                    usage_tokens = chunk["usage"]["completion_tokens"]
                if _has_text(chunk):
                    now = clock()
                    first = first if first is not None else now
                    last = now
                    chunks += 1
    except urllib.error.HTTPError as e:
        return Result(False, error=f"HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return Result(False, error=type(e).__name__ + (f": {e.reason}" if hasattr(e, "reason") else ""))
    end = clock()
    if first is None:
        return Result(False, latency=end - start, error="no tokens in response")
    tokens = usage_tokens or chunks
    tpot = (last - first) / (tokens - 1) if tokens > 1 else None
    return Result(True, first - start, tpot, end - start, tokens)


def percentile(xs: list[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (numpy's default)."""
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


@dataclass
class Level:
    concurrency: int  # closed loop: users; 0 in open loop
    requests: int
    errors: int
    seconds: float
    ttft_p50: float | None
    ttft_p95: float | None
    tpot_p50: float | None
    tpot_p95: float | None
    output_tokens_per_s: float
    tokens_per_s_per_user: float | None  # 1 / p50 TPOT: the typing speed one user sees
    goodput: float  # share of requests that met both SLOs individually
    passed: bool
    error_kinds: dict = field(default_factory=dict)
    rate: float | None = None  # open loop: requests per second offered
    achieved_rate: float | None = None  # requests per second completed


def summarise(concurrency: int, results: list[Result], seconds: float, slo_ttft: float, slo_tpot: float,
              max_errors: float, rate: float | None = None) -> Level:
    ok = [r for r in results if r.ok]
    ttft = [r.ttft for r in ok]
    tpot = [r.tpot for r in ok if r.tpot is not None]
    errors = len(results) - len(ok)
    kinds: dict[str, int] = {}
    for r in results:
        if not r.ok:
            kinds[r.error or "error"] = kinds.get(r.error or "error", 0) + 1
    good = sum(1 for r in ok if r.ttft <= slo_ttft and (r.tpot is None or r.tpot <= slo_tpot))
    t95, p95 = percentile(ttft, 0.95), percentile(tpot, 0.95)
    p50 = percentile(tpot, 0.5)
    passed = (bool(ok) and errors / len(results) <= max_errors and t95 <= slo_ttft
              and (p95 is None or p95 <= slo_tpot))
    return Level(
        concurrency=concurrency, requests=len(results), errors=errors, seconds=seconds,
        ttft_p50=percentile(ttft, 0.5), ttft_p95=t95, tpot_p50=p50, tpot_p95=p95,
        output_tokens_per_s=sum(r.output_tokens for r in ok) / seconds if seconds > 0 else 0.0,
        tokens_per_s_per_user=1 / p50 if p50 else None,
        goodput=good / len(results) if results else 0.0, passed=passed, error_kinds=kinds,
        rate=rate, achieved_rate=len(ok) / seconds if seconds > 0 else 0.0,
    )


def run_level(send, concurrency: int, requests: int) -> tuple[list[Result], float]:
    """Keep `concurrency` requests in flight until `requests` have been sent. send(i) -> Result."""
    lock = threading.Lock()
    counter = iter(range(requests))
    results: list[Result] = []

    def worker():
        while True:
            with lock:
                i = next(counter, None)
            if i is None:
                return
            r = send(i)
            with lock:
                results.append(r)

    start = time.perf_counter()
    with ThreadPoolExecutor(concurrency) as pool:
        for _ in range(concurrency):
            pool.submit(worker)
    return results, time.perf_counter() - start


def run_open(send, rate: float, requests: int, seed: int, max_inflight: int = 256) -> tuple[list[Result], float]:
    """Send `requests` at random (exponential gaps, mean 1/rate) regardless of how many are in flight.
    send(i, due) -> Result, where `due` is when the request was scheduled."""
    rnd = random.Random(seed)
    results: list[Result] = []
    lock = threading.Lock()

    def one(i: int, due: float) -> None:
        r = send(i, due)
        with lock:
            results.append(r)

    start = time.perf_counter()
    due = start
    with ThreadPoolExecutor(max_inflight) as pool:
        for i in range(requests):
            due += rnd.expovariate(rate)
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            pool.submit(one, i, due)
    return results, time.perf_counter() - start


def sweep_open(send, rates: list[float], seconds_per_level: float, slo_ttft: float, slo_tpot: float,
               max_errors: float, stop_after_fail: bool = True, progress=None, seed: int = 0) -> list[Level]:
    out: list[Level] = []
    offset = 0
    for rate in rates:
        n = max(round(rate * seconds_per_level), 8)
        base = offset
        results, secs = run_open(lambda i, due, b=base: send(b + i, due), rate, n, seed + offset)
        offset += n
        lvl = summarise(0, results, secs, slo_ttft, slo_tpot, max_errors, rate=rate)
        out.append(lvl)
        if progress:
            progress(lvl)
        if stop_after_fail and not lvl.passed and len(out) >= 2 and not out[-2].passed:
            break
    return out


def sweep(send, levels: list[int], requests_per_user: int, slo_ttft: float, slo_tpot: float,
          max_errors: float, stop_after_fail: bool = True, progress=None) -> list[Level]:
    out: list[Level] = []
    seed = 0
    for c in levels:
        n = max(c * requests_per_user, 8)
        base = seed
        results, secs = run_level(lambda i, b=base: send(b + i), c, n)
        seed += n
        lvl = summarise(c, results, secs, slo_ttft, slo_tpot, max_errors)
        out.append(lvl)
        if progress:
            progress(lvl)
        if stop_after_fail and not lvl.passed and len(out) >= 2 and not out[-2].passed:
            break  # two failures in a row: past the knee
    return out


def best(levels: list[Level]) -> Level | None:
    """Highest concurrency that passed, with every lower level passing too."""
    top = None
    for lvl in sorted(levels, key=lambda x: (x.concurrency, x.rate or 0)):
        if not lvl.passed:
            break
        top = lvl
    return top


# ---------- Prometheus SLO rules for vLLM ----------

# Bucket boundaries vLLM's V1 engine exports (vllm/v1/metrics/buckets.py, main branch, checked
# 2026-12-29). A latency target must sit on a boundary, or the share of fast requests can't be
# counted exactly from the histogram.
VLLM_TTFT_BUCKETS = (0.001, 0.005, 0.01, 0.02, 0.04, 0.06, 0.08, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5,
                     10.0, 20.0, 40.0, 80.0, 160.0, 640.0, 2560.0)
VLLM_TPOT_BUCKETS = (0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5, 10.0,
                     20.0, 40.0, 80.0)
# Multiwindow, multi-burn-rate alerts (Google SRE workbook, "Alerting on SLOs"): a long window
# proves the burn is real, a short one ends the alert quickly once it stops.
BURN_ALERTS = (
    ("Fast", 14.4, "1h", "5m", "page"),  # 2% of a 30-day budget in an hour
    ("Slow", 6.0, "6h", "30m", "page"),  # 5% in 6 hours
    ("Drift", 1.0, "3d", "6h", "ticket"),  # spending the whole budget at this rate
)


def le_matcher(x: float) -> str:
    """Match a bucket's le label as Python clients write it ("1.0") and as Prometheus 3 stores it ("1")."""
    py = repr(float(x))
    go = f"{float(x):g}" if float(x) != int(x) else str(int(x))
    return "|".join(sorted({py, go}))  # le values are plain numbers, so the unescaped "." is harmless


def slo_rules(ttft: float, tpot: float, objective: float, selector: str = "", label: str = "model_name") -> str:
    """Prometheus rules (plain rule-file YAML) for two SLOs on vLLM's histograms:
    `objective` of requests get their first token within `ttft` s, and type at `tpot` s per token or faster."""
    for value, buckets, name in ((ttft, VLLM_TTFT_BUCKETS, "--ttft"), (tpot, VLLM_TPOT_BUCKETS, "--tpot")):
        if value not in buckets:
            near = ", ".join(f"{b:g}" for b in buckets if value / 4 <= b <= value * 4)
            raise ValueError(f"{name} {value:g} is not a vLLM histogram bucket; nearby: {near}")
    if not 0 < objective < 1:
        raise ValueError("--objective must be between 0 and 1, e.g. 0.99")
    budget = round(1 - objective, 10)
    sel = selector.strip().strip("{}")
    slos = (
        ("ttft", "vllm:time_to_first_token_seconds", ttft, "time to first token"),
        ("tpot", "vllm:request_time_per_output_token_seconds", tpot, "time per output token"),
    )
    windows = sorted({w for _, _, long, short, _ in BURN_ALERTS for w in (long, short)},
                     key=lambda w: int(w[:-1]) * {"m": 1, "h": 60, "d": 1440}[w[-1]])
    out = [
        f"# Generated by llm-slo {__version__}: llm-slo rules --ttft {ttft:g} --tpot {tpot:g} "
        f"--objective {objective:g}" + (f" --selector '{selector}'" if selector else ""),
        (f"# SLOs: {objective:.2%} of requests get the first token within {ttft:g} s, and {objective:.2%} "
        f"generate at {tpot:g} s per token or faster."),
        f"# Error budget {budget:.2%}. Alerts: multiwindow burn rates (Google SRE workbook).",
        "groups:",
    ]
    for key, metric, target, what in slos:
        le = le_matcher(target)
        inner = f"{sel}," if sel else ""
        out += [f"  - name: llm-slo-{key}", "    rules:"]
        for w in windows:
            out += [
                f"      - record: llm_slo:{key}_slow_ratio:rate{w}",
                "        expr: |",
                "          1 - (",
                f"            sum by ({label}) (rate({metric}_bucket{{{inner}le=~\"{le}\"}}[{w}]))",
                "            /",
                f"            sum by ({label}) (rate({metric}_count{{{sel}}}[{w}]))".replace("{}", ""),
                "          )",
            ]
        for name, burn, long, short, severity in BURN_ALERTS:
            limit = round(burn * budget, 10)
            out += [
                f"      - alert: LLM{key.upper()}BudgetBurn{name}",
                "        expr: |",
                f"          llm_slo:{key}_slow_ratio:rate{long} > {limit:g}",
                "          and",
                f"          llm_slo:{key}_slow_ratio:rate{short} > {limit:g}",
                f"        for: {'2m' if severity == 'page' else '15m'}",
                "        labels:",
                f"          severity: {severity}",
                f"          slo: {key}",
                "        annotations:",
                f"          summary: \"{{{{ $labels.{label} }}}}: {what} "
                + (f"is burning its error budget {burn:g}x too fast" if burn > 1
                   else "is using its error budget faster than it lasts") + "\"",
                (f"          description: \"{{{{ $value | humanizePercentage }}}} of requests over the last {long} "
                f"missed {target:g} s (budget {budget:.2%}).\""),
            ]
    return "\n".join(out) + "\n"


# ---------- mock engine ----------

class MockEngine:
    """A fake continuous-batching engine for trying the tool and for tests.

    Up to `batch` requests decode together; each step takes step_ms + per_seq_ms x running
    requests, like a memory-bandwidth-bound GPU. Requests beyond the batch wait in a queue,
    which is what makes time to first token blow up past the knee.
    """

    def __init__(self, batch: int = 8, step_ms: float = 20, per_seq_ms: float = 2, prefill_ms: float = 30,
                 tokens: int = 64, fail_every: int = 0):
        self.batch, self.step, self.per_seq = batch, step_ms / 1e3, per_seq_ms / 1e3
        self.prefill, self.tokens, self.fail_every = prefill_ms / 1e3, tokens, fail_every
        self.slots = threading.Semaphore(batch)
        self.lock = threading.Lock()
        self.running = 0
        self.seen = 0

    def handler(self):
        engine = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with engine.lock:
                    engine.seen += 1
                    fail = engine.fail_every and engine.seen % engine.fail_every == 0
                if fail:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                n = min(int(body.get("max_tokens") or engine.tokens), engine.tokens)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                with engine.slots:
                    with engine.lock:
                        engine.running += 1
                    try:
                        time.sleep(engine.prefill)
                        for i in range(n):
                            with engine.lock:
                                running = engine.running
                            time.sleep(engine.step + engine.per_seq * running)
                            chunk = {"choices": [{"index": 0, "delta": {"content": f"t{i} "}}]}
                            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                            self.wfile.flush()
                    finally:
                        with engine.lock:
                            engine.running -= 1
                usage = {"choices": [], "usage": {"completion_tokens": n}}
                self.wfile.write(f"data: {json.dumps(usage)}\n\ndata: [DONE]\n\n".encode())
                self.wfile.flush()
                self.close_connection = True

        return H


def serve_mock(port: int, engine: MockEngine) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), engine.handler())
    srv.daemon_threads = True
    return srv


# ---------- CLI ----------

def _ms(x: float | None) -> str:
    return "-" if x is None else f"{x * 1e3:,.0f}"


def _load(x: Level) -> str:
    return f"{x.rate:g}" if x.rate is not None else str(x.concurrency)


def print_table(levels: list[Level], slo_ttft: float, slo_tpot: float) -> None:
    head = "req/s" if levels and levels[0].rate is not None else "users"
    print(f"{head:>6}{'reqs':>6}{'err':>5}{'TTFT p50':>10}{'TTFT p95':>10}{'TPOT p50':>10}{'TPOT p95':>10}"
          f"{'tok/s/user':>11}{'tok/s total':>12}{'done/s':>8}{'goodput':>9}  SLO")
    for x in levels:
        print(f"{_load(x):>6}{x.requests:>6}{x.errors:>5}{_ms(x.ttft_p50):>10}{_ms(x.ttft_p95):>10}"
              f"{_ms(x.tpot_p50):>10}{_ms(x.tpot_p95):>10}"
              f"{(f'{x.tokens_per_s_per_user:.0f}' if x.tokens_per_s_per_user else '-'):>11}"
              f"{x.output_tokens_per_s:>12.0f}{(x.achieved_rate or 0):>8.2f}{x.goodput:>9.0%}  {'pass' if x.passed else 'FAIL'}")
    print(f"\ntimes in ms; done/s = requests completed per second. "
          f"SLO: p95 TTFT <= {slo_ttft * 1e3:,.0f} ms, p95 TPOT <= {slo_tpot * 1e3:,.0f} ms")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="llm-slo", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sweep", help="find the most concurrent users the endpoint serves within the SLO")
    s.add_argument("url", help="OpenAI-compatible base URL, e.g. http://localhost:8000/v1")
    s.add_argument("--model", required=True)
    s.add_argument("--concurrency", default="1,2,4,8,16,32", help="levels to try (default 1,2,4,8,16,32)")
    s.add_argument("--rates", help="open loop instead: requests per second to offer, e.g. 0.5,1,2")
    s.add_argument("--seconds-per-level", type=float, default=60,
                   help="open loop: how long each rate runs (default 60; at least 8 requests)")
    s.add_argument("--requests-per-user", type=int, default=4, help="requests per level = users x this (min 8)")
    s.add_argument("--prompt-words", type=int, default=200, help="words in each synthetic prompt (~1.3 tokens each)")
    s.add_argument("--max-tokens", type=int, default=128, help="output tokens per request")
    s.add_argument("--slo-ttft", type=float, default=2.0, help="p95 time to first token, seconds (default 2)")
    s.add_argument("--slo-tpot", type=float, default=0.1,
                   help="p95 time per output token, seconds (default 0.1 = 10 tokens/s)")
    s.add_argument("--max-errors", type=float, default=0.01, help="error share allowed per level (default 0.01)")
    s.add_argument("--require", type=float,
                   help="exit 2 unless this many users (or req/s with --rates) pass: use as a CI gate")
    s.add_argument("--no-stop", action="store_true", help="run every level, even after two failures")
    s.add_argument("--warmup", type=int, default=2, help="requests sent first and not counted (default 2)")
    s.add_argument("--seed", type=int, help="prompt seed, to repeat a run exactly (default: random per run)")
    s.add_argument("--timeout", type=float, default=120)
    s.add_argument("--api-key-env", default="OPENAI_API_KEY", help="environment variable holding the API key")
    s.add_argument("--json", action="store_true")

    m = sub.add_parser("mock", help="run a fake continuous-batching engine to try the tool")
    m.add_argument("--port", type=int, default=8000)
    m.add_argument("--batch", type=int, default=8, help="requests decoded together (default 8)")
    m.add_argument("--step-ms", type=float, default=20)
    m.add_argument("--per-seq-ms", type=float, default=2)
    m.add_argument("--prefill-ms", type=float, default=30)
    m.add_argument("--tokens", type=int, default=64)
    r = sub.add_parser("rules", help="print Prometheus SLO burn-rate rules for a vLLM deployment")
    r.add_argument("--ttft", type=float, default=2.5, help="time to first token target, seconds (a vLLM bucket)")
    r.add_argument("--tpot", type=float, default=0.1, help="time per output token target, seconds (a vLLM bucket)")
    r.add_argument("--objective", type=float, default=0.99, help="share of requests that must meet it (0.99)")
    r.add_argument("--selector", default="", help='extra label matchers, e.g. \'namespace="llm"\'')
    r.add_argument("--by", default="model_name", help="label to alert per (default model_name)")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)

    if a.cmd == "rules":
        try:
            sys.stdout.write(slo_rules(a.ttft, a.tpot, a.objective, a.selector, a.by))
        except ValueError as e:
            p.error(str(e))
        return 0

    if a.cmd == "mock":
        srv = serve_mock(a.port, MockEngine(a.batch, a.step_ms, a.per_seq_ms, a.prefill_ms, a.tokens))
        print(f"mock engine on http://127.0.0.1:{a.port}/v1 (batch {a.batch}); Ctrl-C to stop", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0

    try:
        levels = sorted({int(x) for x in a.concurrency.split(",") if x.strip()})
        rates = sorted({float(x) for x in a.rates.split(",") if x.strip()}) if a.rates else []
    except ValueError:
        p.error("--concurrency takes numbers like 1,2,4,8; --rates like 0.5,1,2")
    if not levels or levels[0] < 1 or (a.rates and (not rates or rates[0] <= 0)):
        p.error("--concurrency levels must be 1 or more, and --rates above 0")
    key = os.environ.get(a.api_key_env)
    seed = a.seed if a.seed is not None else random.randrange(10**9)

    def send(i: int, due: float | None = None) -> Result:
        return stream_request(a.url, a.model, prompt(a.prompt_words, seed * 1_000_000 + i), a.max_tokens, key,
                              a.timeout, due=due)

    for i in range(a.warmup):
        r = send(-1 - i)
        if not r.ok and i == 0:
            print(f"warning: warm-up request failed: {r.error}", file=sys.stderr)

    def progress(lvl: Level) -> None:
        if not a.json:
            load = f"{lvl.rate:g} req/s" if lvl.rate is not None else f"{lvl.concurrency} users"
            print(f"  {load}: p95 TTFT {_ms(lvl.ttft_p95)} ms, p95 TPOT {_ms(lvl.tpot_p95)} ms, "
                  f"{lvl.errors} errors -> {'pass' if lvl.passed else 'FAIL'}", file=sys.stderr, flush=True)

    if rates:
        out = sweep_open(send, rates, a.seconds_per_level, a.slo_ttft, a.slo_tpot, a.max_errors,
                         stop_after_fail=not a.no_stop, progress=progress, seed=seed)
    else:
        out = sweep(send, levels, a.requests_per_user, a.slo_ttft, a.slo_tpot, a.max_errors,
                    stop_after_fail=not a.no_stop, progress=progress)
    top = best(out)
    reached = (top.rate if rates else top.concurrency) if top else 0
    ok = a.require is None or reached >= a.require

    if a.json:
        print(json.dumps({"url": a.url, "model": a.model, "slo": {"ttft_s": a.slo_ttft, "tpot_s": a.slo_tpot,
                          "max_errors": a.max_errors}, "seed": seed, "mode": "open" if rates else "closed",
                          "max_users_within_slo": 0 if rates else reached,
                          "max_rate_within_slo": reached if rates else None,
                          "require": a.require, "passed": ok, "levels": [asdict(x) for x in out]}, indent=2))
        return 0 if ok else 2

    print(f"\n{a.model} at {a.url}: {a.prompt_words}-word prompts, {a.max_tokens} output tokens\n")
    print_table(out, a.slo_ttft, a.slo_tpot)
    print()
    if top:
        what = f"max rate within SLO: {top.rate:g} req/s" if rates else f"max users within SLO: {top.concurrency}"
        print(f"{what} ({top.output_tokens_per_s:.0f} output tokens/s in total)")
    else:
        print("no level met the SLO: even one user is too slow, or the endpoint returned errors")
        for x in out:
            if x.error_kinds:
                print(f"  {_load(x)}: " + ", ".join(f"{k} x{v}" for k, v in x.error_kinds.items()))
    if a.require is not None:
        print(f"required {a.require:g} {'req/s' if rates else 'users'}: {'pass' if ok else 'FAIL'}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
