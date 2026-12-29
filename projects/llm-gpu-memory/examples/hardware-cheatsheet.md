# The AI hardware cheat-sheet, computed

Generated 2026-12-29 by `examples/hardware_cheatsheet.py` with llm-gpu-memory 0.5.0, from each model's live Hugging Face config. Prices: cheapest listed on-demand, checked 2026-12-20. Every user holds a full conversation of the stated length.

Columns: devices needed (1, 2, 4 or 8 in one server; one for a laptop) · tokens per second each user gets · GPU cost per user per month · GPU energy in kWh per 1M output tokens at rated power.

## Team chatbot, small model

`meta-llama/Llama-3.1-8B-Instruct` (8.0B params), 32 users x 8,192 tokens, weights bf16.

| Device | Devices needed | Tokens/s per user | $ per user per month | kWh per 1M tokens |
|---|--:|--:|--:|--:|
| L4 | 4 | 14 | $73.46 | 0.18 |
| L40S | 2 | 21 | $84.91 | 0.30 |
| A100-80GB | 1 | 24 | $72.77 | 0.14 |
| H100-80GB | 1 | 40 | $104.71 | 0.15 |
| H200 | 1 | 57 | $180.49 | 0.11 |
| MI300X | 1 | 63 | - | 0.10 |
| RTX-5090 | 2 | 43 | - | 0.23 |
| M5-Max-128GB | 1 | 7 | - | - |

## Company chatbot, 70B in fp8

`meta-llama/Llama-3.3-70B-Instruct` (70.6B params), 32 users x 8,192 tokens, weights fp8.

| Device | Devices needed | Tokens/s per user | $ per user per month | kWh per 1M tokens |
|---|--:|--:|--:|--:|
| L4 | 8 | 9 | $146.91 | 0.54 |
| L40S | 4 | 13 | $169.82 | 0.92 |
| A100-80GB | 4 | 31 | $291.09 | 0.44 |
| H100-80GB | 4 | 51 | $418.84 | 0.47 |
| H200 | 2 | 37 | $360.99 | 0.33 |
| MI300X | 1 | 20 | - | 0.32 |
| RTX-5090 | 8 | 55 | - | 0.73 |
| M5-Max-128GB | doesn't fit on 1 |  |  |  |

## Long documents, 32K tokens each

`Qwen/Qwen2.5-7B-Instruct` (7.6B params), 8 users x 32,768 tokens, weights bf16.

| Device | Devices needed | Tokens/s per user | $ per user per month | kWh per 1M tokens |
|---|--:|--:|--:|--:|
| L4 | 2 | 12 | $146.91 | 0.42 |
| L40S | 1 | 17 | $169.82 | 0.71 |
| A100-80GB | 1 | 40 | $291.09 | 0.34 |
| H100-80GB | 1 | 66 | $418.84 | 0.37 |
| H200 | 1 | 95 | $721.97 | 0.26 |
| MI300X | 1 | 105 | - | 0.25 |
| RTX-5090 | 2 | 71 | - | 0.56 |
| M5-Max-128GB | 1 | 12 | - | - |

## Open mixture-of-experts at scale

`openai/gpt-oss-120b` (116.8B params, mixture of experts (5.8B active)), 64 users x 8,192 tokens, weights published.

| Device | Devices needed | Tokens/s per user | $ per user per month | kWh per 1M tokens |
|---|--:|--:|--:|--:|
| L4 | 8 | 19 | $73.46 | 0.13 |
| L40S | 4 | 27 | $84.91 | 0.22 |
| A100-80GB | 2 | 32 | $72.77 | 0.11 |
| H100-80GB | 2 | 53 | $104.71 | 0.12 |
| H200 | 1 | 38 | $90.25 | 0.08 |
| MI300X | 1 | 42 | - | 0.08 |
| RTX-5090 | 4 | 56 | - | 0.18 |
| M5-Max-128GB | 1 | 5 | - | - |

## One developer, coding model on their own machine

`Qwen/Qwen3-30B-A3B` (30.5B params, mixture of experts (3.4B active)), 1 user x 8,192 tokens, weights int4.

| Device | Devices needed | Tokens/s per user | $ per user per month | kWh per 1M tokens |
|---|--:|--:|--:|--:|
| RTX-5090 | 1 | 433 | - | 0.37 |
| M5-Max-128GB | 1 | 148 | - | - |

With one user and only a few billion active parameters, speed is limited by more than memory bandwidth (kernel launches, sampling, the CPU), so real speeds are often well below this ceiling. Measure yours with [llm-slo](../../llm-slo/).

## Cheapest rented option per workload

| Workload | Device | $ per user per month |
|---|---|--:|
| Team chatbot, small model | 1 x A100-80GB | $72.77 |
| Company chatbot, 70B in fp8 | 8 x L4 | $146.91 |
| Long documents, 32K tokens each | 2 x L4 | $146.91 |
| Open mixture-of-experts at scale | 2 x A100-80GB | $72.77 |

Not every device has every number. MI300X: no on-demand price in the built-in list yet. RTX 5090 and Macs: no on-demand price (you buy them), and Apple doesn't publish chip power. Speed is an upper bound from memory bandwidth (60% of peak); energy counts GPUs at rated power only.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).
