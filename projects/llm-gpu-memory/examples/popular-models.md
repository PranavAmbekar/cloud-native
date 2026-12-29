# What 12 popular open models need to serve 100 users

Generated 2026-12-29 by `examples/popular_models.py` with llm-gpu-memory 0.5.0. Models: the most-downloaded on Hugging Face on 2026-12-28 (rule in the script). Each user holds a 8,192-token conversation. Weights at their published size; KV cache in bf16. Cheapest listed on-demand price (checked 2026-12-20).

| Model | Params | Weights as shipped | Memory per conversation | GPUs for 100 users | Tokens/s per user | $ per user per month |
|---|--:|--:|--:|---|--:|--:|
| deepseek-ai/DeepSeek-V3.2 | 685.4B | 689.5 GB | 0.58 GB | 8 x H200 | 32 | $462.06 |
| Qwen/Qwen3-14B | 14.8B | 29.5 GB | 1.34 GB | 4 x H100-80GB | 49 | $134.03 |
| Qwen/Qwen3-4B-Instruct-2507 | 4.0B | 8.0 GB | 1.21 GB | 2 x H100-80GB | 31 | $67.01 |
| Qwen/Qwen2.5-7B-Instruct | 7.6B | 15.2 GB | 0.47 GB | 1 x H100-80GB | 32 | $33.51 |
| openai/gpt-oss-20b | 20.9B | 13.8 GB | 0.20 GB | 1 x H100-80GB | 59 | $33.51 |
| Qwen/Qwen3-8B | 8.2B | 16.4 GB | 1.21 GB | 2 x H100-80GB | 29 | $67.01 |
| Qwen/Qwen3-32B | 32.8B | 65.5 GB | 2.15 GB | 8 x H100-80GB | 57 | $268.06 |
| meta-llama/Llama-3.1-8B-Instruct | 8.0B | 16.1 GB | 1.07 GB | 2 x H100-80GB | 33 | $67.01 |
| Qwen/Qwen2.5-3B-Instruct | 3.1B | 6.2 GB | 0.30 GB | 1 x H100-80GB | 55 | $33.51 |
| deepseek-ai/DeepSeek-R1 | 684.5B | 688.6 GB | 0.58 GB | 8 x H200 | 32 | $462.06 |
| Qwen/Qwen3-Coder-30B-A3B-Instruct | 30.5B | 61.1 GB | 0.81 GB | 4 x H100-80GB | 57 | $134.03 |
| openai/gpt-oss-120b | 116.8B | 65.2 GB | 0.31 GB | 2 x H100-80GB | 43 | $67.01 |

Speed is an upper bound from memory bandwidth (60% of peak). Mixture-of-experts models read only the experts their batch is routed to; with 100 users that is nearly all of them. Not modelled: prefix caching, speculative decoding, DeepSeek V3.2's small sparse-attention index cache.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).
