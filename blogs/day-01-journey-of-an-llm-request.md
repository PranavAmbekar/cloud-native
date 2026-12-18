# What Actually Happens When You Hit Enter on an AI Prompt: The 8 Hops of an LLM Request

*AI Infrastructure series, Day 1*

*By Pranav Ambekar, Cloud & Platform Engineer*

---

You type a question into a chatbot, press Enter, and about half a second later words start streaming back.

Most people see magic. As an infrastructure engineer, I see something more familiar: a request crossing a load balancer, a gateway, a queue, a scheduler, and a very expensive piece of hardware. Then a response streams back over a connection that has to stay open for many seconds.

I've spent the last four years building and running cloud-native platforms: Kubernetes, AWS, observability stacks, disaster recovery. Starting today, I'm writing one post a day on the infrastructure that makes AI work: GPUs, networking, inference serving, Kubernetes for ML, MLOps and LLMOps. It's written for people who already know how to run production systems and want to understand what changes when the workload is a model.

We start with the most basic question: **what happens to one prompt, end to end?**

---

## The big picture

```
 You
  │  HTTPS (stays open, response is streamed)
  ▼
┌──────────────────────┐
│ 1. Edge              │  DNS, CDN/WAF, TLS termination, global load balancing
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 2. API / AI Gateway  │  Auth, token-based rate limits, quotas, priority tiers
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 3. Pre-processing    │  Safety checks, prompt templating, tokenization (CPU)
└─────────┬────────────┘
          ▼
┌──────────────────────┐
│ 4. Router            │  Picks model + replica (load- and cache-aware)
└─────────┬────────────┘
          ▼
┌──────────────────────────────────────────────┐
│ 5. Inference engine (vLLM / SGLang / TRT-LLM)│
│    Scheduler → continuous batching           │
│    KV-cache memory manager (paged blocks)    │
│                                              │
│    6. PREFILL  (read the whole prompt)       │  compute-bound   → TTFT
│    7. DECODE   (one token per step, loop)    │  memory-bound    → ITL
└─────────┬────────────────────────────────────┘
          ▼
┌──────────────────────┐
│ 8. Stream back       │  Detokenize, output filters, SSE chunks, usage metering
└──────────────────────┘
```

Hops 1–4 will look familiar to anyone who has run a web platform. Hops 5–7 are where AI infrastructure gets different. Let's go through them one at a time.

---

## Hop 1 — The edge: same as always, except connections last a long time

Your request hits DNS, then a global load balancer or CDN, a WAF, and TLS termination. Nothing unusual so far.

The first difference is **connection lifetime**. A typical REST call is done in under 100 ms. An LLM response is streamed token by token, usually over Server-Sent Events (SSE). A long answer, or an agent that runs for a while, can hold that connection open for 30 seconds to several minutes.

**What that means for infra:**
- Idle timeouts on load balancers and ingress controllers have to be raised, or responses get cut off mid-sentence.
- Proxy buffering has to be turned off so tokens reach the user as they are produced.
- Capacity planning has to count concurrent connections, not only requests per second.

---

## Hop 2 — The gateway: you rate-limit tokens, not requests

In a normal API, one request costs about the same as the next. With LLMs, a one-line question and a request with a 100-page document attached can differ in cost by **1,000×**.

So AI gateways meter by tokens:
- **Authentication and tenant lookup**: who is calling and which plan they're on.
- **Rate limits in TPM/RPM** (tokens per minute, requests per minute). Input and output tokens are often counted separately.
- **Priority tiers**: paid or interactive traffic goes ahead of batch jobs when GPUs are busy.
- **Budget guards**: a cap on `max_tokens` so one runaway request can't take over a GPU.

If you've built API gateways on Kong, Envoy or AWS API Gateway, the pattern is the same. The unit of cost is what changes.

---

## Hop 3 — Pre-processing: safety checks and turning text into numbers

Before the expensive hardware is involved, the platform does some cheap work, mostly on CPUs:

1. **Input safety and policy checks.** Smaller classifier models scan the prompt.
2. **Prompt assembly.** The system prompt, conversation history, tool definitions and any retrieved documents (RAG) are added. Your 20-word question can become a 20,000-token prompt at this step.
3. **Tokenization.** Text is split into tokens, which are pieces of words mapped to integer IDs. `"Kubernetes is great"` becomes something like `[42, 7811, 318, 1049]`. The model only ever sees these integers.

Token count is the number everything downstream depends on: cost, latency, memory and rate limits.

---

## Hop 4 — The router: picking which GPU replica gets the request

A large model doesn't run on one GPU. It runs on **replicas**, and each replica is a group of GPUs (for example 8 GPUs in one server) holding a full copy of the model. A popular model can have hundreds of replicas across several regions.

The router picks one. Round-robin works poorly here, because replicas are stateful in an important way: each one holds a **KV cache** (more on that below) for prompts it has recently processed.

Modern routers are **cache-aware**. If your conversation's first 10,000 tokens were processed on replica #37 a minute ago, sending the next turn back to #37 means it can skip recomputing them. That reduces latency and GPU cost a lot. NVIDIA's Dynamo, for example, picks a worker based on how much of the prompt is already cached on it, together with how loaded that worker is.

**Infra parallel:** it's similar to sticky sessions, except the "session" is gigabytes of GPU memory and a wrong routing choice wastes GPU-seconds.

---

## Hop 5 — The inference engine: a scheduler wrapped around a GPU

Now the request reaches an inference engine such as **vLLM**, **SGLang** or **TensorRT-LLM**. The best way to think about it is as a **scheduler and memory manager**, with the model math as one part of it.

Two ideas make modern engines fast:

### Continuous batching
GPUs are most efficient when they process many requests at once. The old approach, **static batching**, put 32 requests in a batch and waited until all of them finished. If one request needed 500 tokens and another needed 10, the short one's slot sat idle for 490 steps.

**Continuous batching** (also called iteration-level scheduling) re-forms the batch after *every single token step*. Finished requests leave, waiting requests join, and the GPU stays busy. Every serious inference engine works this way today.

### Paged KV-cache memory (PagedAttention)
Each request in progress needs GPU memory for its KV cache, which grows by one entry per token. Earlier systems reserved one large contiguous block per request, sized for the worst case, and wasted most of it. vLLM's **PagedAttention** splits that memory into small fixed-size blocks and keeps a per-request table pointing to them, the same way an operating system manages virtual memory with pages. Less waste means more requests fit in memory at the same time, which means more throughput.

---

## Hop 6 — Prefill: reading your whole prompt at once

The model now processes your entire prompt in **one parallel pass**. For every token, at every layer, it computes "key" and "value" vectors and stores them. That stored data is the **KV cache**: the model's working memory of your conversation.

Prefill does a lot of math in parallel, so it is **compute-bound**: it keeps the GPU's tensor cores busy. Its duration mostly determines **TTFT (Time To First Token)**, the pause before the first word appears.

How big is the KV cache? Take a Llama-3-70B-class model (80 layers, 8 KV heads, head dimension 128) at 16-bit precision:

```
per token  = 2 (K and V) × 80 layers × 8 heads × 128 dims × 2 bytes
           ≈ 320 KB per token

8,000-token conversation  ≈ 2.6 GB of GPU memory
```

That's **2.6 GB for one user's conversation**. Multiply by a few hundred concurrent users and it's clear why GPU memory, not compute, is usually the limiting resource.

---

## Hop 7 — Decode: one token at a time

Now the model generates the answer one token per step. Each step it:
1. Runs the newest token through every layer,
2. Reads the KV cache for everything earlier in the conversation,
3. Produces a probability for every token in its vocabulary,
4. Samples one token, appends it, and repeats.

The important part for infrastructure is that **each decode step has to read all of the model's weights from GPU memory**. Very little math is done per byte read, so decode is **memory-bandwidth-bound**, not compute-bound.

Here's an approximate calculation:

```
Model:         70B parameters in FP8  → ~70 GB of weights
GPU memory BW: ~8 TB/s  (Blackwell-class HBM)

Time to read all weights once:  70 GB ÷ 8 TB/s ≈ 8.75 ms
→ upper bound for ONE request ≈ 114 tokens/sec
```

Now batch 64 requests. The GPU still reads the weights **once per step**, and those reads serve all 64 sequences. Aggregate throughput goes up by roughly that factor (less in practice, because each request's KV cache also has to be read). **That's why batching makes LLM serving affordable**, and why the scheduler in Hop 5 matters so much.

The time between tokens during decode is **ITL (Inter-Token Latency)**, also called TPOT (time per output token). It is what determines whether the stream feels fast or slow.

This is also why each new GPU generation pushes memory bandwidth so hard. NVIDIA's Rubin generation uses HBM4, with a shipping spec of about **19 TB/s per GPU**, more than double Blackwell's 8 TB/s.

### The newer approach: splitting prefill and decode
Prefill wants compute. Decode wants memory bandwidth. When both run on the same GPU, a long prefill can stall everyone else's decode, which shows up to users as a stuttering stream.

So the newest serving stacks **disaggregate** them: separate pools of GPUs handle prefill and decode. The prefill worker builds the KV cache and transfers it directly, GPU memory to GPU memory over the fast network, to a decode worker, which streams the answer. NVIDIA Dynamo and the open-source llm-d project both work this way. I'll write a full post on it later in this series.

---

## Hop 8 — Streaming back

Each generated token ID is **detokenized** back into text, optionally checked by output filters, and sent as an SSE chunk. When the model emits an end-of-sequence token or reaches `max_tokens`:
- The request leaves the batch and its KV blocks are freed (or kept for a while, in case your next message reuses the prefix).
- **Usage is metered**: input tokens, output tokens and cached tokens, which feed billing and the rate limiter from Hop 2.
- Traces and metrics are emitted.

---

## The metrics that matter (and the one that misleads)

If you run LLM inference, these go on your dashboards:

| Metric | What it tells you | Driven by |
|---|---|---|
| **TTFT** (time to first token) | "Is it responding?" | Queue wait + prefill |
| **ITL / TPOT** | "Does the stream feel smooth?" | Decode speed, batch size |
| **Output tokens/sec (per GPU)** | Cost efficiency | Batching, quantization |
| **Queue depth / waiting requests** | Saturation signal | Load vs. capacity |
| **KV-cache utilization %** | Memory pressure, preemption risk | Context lengths, concurrency |
| **Prefix-cache hit rate** | Routing quality | Cache-aware routing |
| **Goodput** | Requests served *within* your latency SLO | All of the above |

**The misleading one: `GPU utilization %`.** The common metric from `nvidia-smi` / DCGM only reports whether a kernel was running, not how much of the GPU it used. A GPU can show 100% "utilization" while doing slow, memory-bound decode at a fraction of its capacity. **Don't autoscale on it.** Scale on queue depth, KV-cache pressure, or TTFT/ITL against your SLO.

---

## What changes for infrastructure engineers

Here's the summary:

1. **The scarce resource is GPU memory** (for weights and KV cache), not CPU and often not even compute.
2. **Requests vary hugely in cost.** Meter, rate-limit and capacity-plan in tokens.
3. **Replicas are stateful** because of their caches. Routing affects both cost and latency.
4. **Connections are long-lived.** Tune timeouts, buffering and connection limits for streaming.
5. **Autoscaling signals are different.** Use queue depth and latency SLOs, not CPU or GPU utilization.
6. **Cold starts are slow.** Loading 70–700 GB of weights onto GPUs takes minutes, so scaling from zero doesn't work the way it does for stateless pods.

Almost every one of these points will get its own post in the coming weeks.

---

## Coming up tomorrow — Day 2

**"Tokens, Not Requests: The New Unit of Capacity Planning."** How to size an LLM deployment, estimate GPU count from traffic, and why input and output tokens have very different costs.

Code examples for this series are on GitHub: **[github.com/PranavAmbekar/cloud-native](https://github.com/PranavAmbekar/cloud-native)**

If this was useful, follow along. A new post every day. I'd also like to know what you're running in production and which topics you want covered. Leave a comment.

---

### References & further reading
- Kwon et al., *Efficient Memory Management for Large Language Model Serving with PagedAttention* (vLLM), SOSP 2023
- Yu et al., *Orca: A Distributed Serving System for Transformer-Based Generative Models*, OSDI 2022 (continuous batching)
- vLLM blog, *Inside vLLM: Anatomy of a High-Throughput LLM Inference System* — https://vllm.ai/blog/anatomy-of-vllm
- NVIDIA Dynamo docs, *Disaggregated Serving* — https://docs.nvidia.com/dynamo/latest/design-docs/disaggregated-serving
- TechPowerUp, *NVIDIA details the Rubin architecture* (July 2026) — https://www.techpowerup.com/350947/
- TweakTown, *NVIDIA revises Vera Rubin memory bandwidth specs* — https://www.tweaktown.com/news/114304/

*Tags: #AIInfrastructure #MLOps #LLMOps #Kubernetes #GPU #CloudNative #PlatformEngineering*
