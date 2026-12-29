# Example: the same server, two kinds of load test

Same setup as [laptop-ollama.md](laptop-ollama.md): Ollama in Docker on a laptop CPU, Qwen2.5 0.5B,
`OLLAMA_NUM_PARALLEL=4`, 200-word prompts, 128 output tokens, SLO p95 time to first token within 3 s.
Measured 2026-12-29.

## Closed loop: 4 users, each sending the next request when the last one ends

```bash
llm-slo sweep http://127.0.0.1:11434/v1 --model qwen2.5:0.5b --concurrency 4 --requests-per-user 10 \
  --slo-ttft 3 --slo-tpot 0.1
```

```text

 users  reqs  err  TTFT p50  TTFT p95  TPOT p50  TPOT p95 tok/s/user tok/s total  goodput  SLO
     4    40    0     1,896     2,539        35        46         28          79     100%  pass

times in ms. SLO: p95 TTFT <= 3,000 ms, p95 TPOT <= 100 ms
```

A second run of the same command completed 0.63 requests per second with p95 TTFT 2.05 s.
(This run was made before the `done/s` column existed; 79 tokens/s ÷ 128 tokens ≈ 0.62 requests/s.)

## Open loop: requests arriving at random, like real users

```bash
llm-slo sweep http://127.0.0.1:11434/v1 --model qwen2.5:0.5b --rates 0.2,0.3,0.4,0.5 \
  --seconds-per-level 90 --slo-ttft 3 --slo-tpot 0.1 --no-stop
```

```text
 req/s  reqs  err  TTFT p50  TTFT p95  TPOT p50  TPOT p95 tok/s/user tok/s total  goodput  SLO
   0.2    18    0       728     2,027        42        68         24          25      94%  pass
   0.3    27    0       775     2,011        45        56         22          36     100%  pass
   0.4    36    0       786     2,642        48        78         21          37      97%  pass
   0.5    45    0    11,056    25,214        45        67         22          60      27%  FAIL

times in ms. SLO: p95 TTFT <= 3,000 ms, p95 TPOT <= 100 ms

max rate within SLO: 0.4 req/s (37 output tokens/s in total)
```

## What it shows

- **The closed-loop test says the server handles about 0.6 requests a second** with a p95 wait
  of 2-2.5 s for the first token.
- **Real traffic at 0.5 requests a second, below that, waits 25 s at p95.** Random arrivals
  come in bursts; a burst fills the 4 slots and the queue behind it drains slowly.
- **Why the closed loop flatters the server:** its users wait politely. When the server slows
  down, they send less, so the queue never builds. Real users don't wait for each other.
  This is called coordinated omission.
- **Even far below capacity, random arrivals cost something:** at 0.2 requests a second (a third
  of capacity) the p95 wait was 2.0 s, against 0.75 s for a single closed-loop user.
- **Plan for headroom.** Here the open-loop limit (0.4/s) is about two thirds of what the
  closed-loop test suggested.

Small samples (18-45 requests per level, one run each), on a laptop CPU: treat the numbers as
the shape of the effect, not a benchmark. llm-slo times open-loop requests from when they were
due, so a backed-up client can't hide the wait.
