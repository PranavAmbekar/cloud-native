# Example: a small model on a laptop, measured

A reproducible run on a laptop: Ollama in Docker on the CPU (12 cores, 8 GB given to Docker),
serving Qwen2.5 0.5B with `OLLAMA_NUM_PARALLEL=4`, so the engine decodes up to 4 requests at once.
Measured 2026-12-29. Your machine will give different numbers; the shape is the point.

```bash
docker run -d --name ollama -e OLLAMA_NUM_PARALLEL=4 -p 127.0.0.1:11434:11434 ollama/ollama
docker exec ollama ollama pull qwen2.5:0.5b

llm-slo sweep http://127.0.0.1:11434/v1 --model qwen2.5:0.5b \
  --concurrency 1,2,4,8,16 --slo-ttft 3 --slo-tpot 0.1 --no-stop
```

SLO: p95 time to first token within 3 s, p95 time per output token within 100 ms (10 tokens/s).
200-word prompts, 128 output tokens, fresh prompts for every run.

## Run 1

```text

 users  reqs  err  TTFT p50  TTFT p95  TPOT p50  TPOT p95 tok/s/user tok/s total  goodput  SLO
     1     8    0       515       636        16        23         63          47     100%  pass
     2     8    0     1,027     1,099        26        29         39          59     100%  pass
     4    16    0     1,941     3,070        39        55         26          68      81%  FAIL
     8    32    0     7,462    10,786        42        62         24          73      12%  FAIL
    16    64    0    21,116    23,557        41        57         24          76       6%  FAIL

times in ms. SLO: p95 TTFT <= 3,000 ms, p95 TPOT <= 100 ms

max users within SLO: 2 (59 output tokens/s in total)
```

## Run 2

```text

 users  reqs  err  TTFT p50  TTFT p95  TPOT p50  TPOT p95 tok/s/user tok/s total  goodput  SLO
     1     8    0       482       749        15        18         68          52     100%  pass
     2     8    0       757       992        26        36         38          60     100%  pass
     4    16    0     2,059     2,346        43        48         23          67     100%  pass
     8    32    0     9,773    14,256        62        75         16          55      12%  FAIL
    16    64    0    26,650    32,254        57        84         18          57       6%  FAIL

times in ms. SLO: p95 TTFT <= 3,000 ms, p95 TPOT <= 100 ms

max users within SLO: 4 (67 output tokens/s in total)
```

## What it shows

- **Up to 4 users, everyone is served at once.** That is the engine's `OLLAMA_NUM_PARALLEL=4`.
  Each extra user slows typing a little (time per token 15 → 43 ms) and the first token waits
  for the prompts ahead of it to be read.
- **Past 4 users, requests queue.** Total throughput barely moves (68 → 76 and 67 → 57 tokens/s
  from 4 to 16 users), but the p95 wait for the first token goes from 2.3–3.1 s to 24–32 s.
  The GPU (here, CPU) was already full; more users only lengthen the queue.
- **Throughput alone hides this.** A dashboard of tokens per second looks fine at 16 users.
  Time to first token at p95 is what users feel, and it is what the SLO has to be written on.
- **Run-to-run noise is real.** 4 users passed in one run and just missed in the other
  (p95 TTFT 3.07 s vs a 3 s target). Run more than once, and keep some headroom.

A note on caching: an earlier run reused the same prompts as the run before it, and Ollama
answered the repeats from its prompt cache: time to first token at 1 user dropped from about
500 ms to 79 ms. llm-slo now salts every run's prompts with a random seed (`--seed` to repeat one).
