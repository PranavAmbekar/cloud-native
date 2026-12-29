# Which open models run on your own machine

Generated 2026-12-29 by `examples/own_machine.py` with llm-gpu-memory 0.5.0, from each model's live Hugging Face config. One user, 8,192-token conversation, weights in 4-bit (gpt-oss as published, already 4-bit), KV cache bf16. Macs: 75% of unified memory, about what macOS lets the GPU use by default. RTX cards: 90%.

Speed is a ceiling from memory bandwidth (60% of peak). Local engines usually land below it, especially for small mixture-of-experts models. NVIDIA doesn't list the RTX 4090's bandwidth, so it shows fit only.

| Model | Params (active) | Weights | RTX-4090 | RTX-5090 | M5-Pro-64GB | M5-Max-128GB |
|---|--:|--:|---|---|---|---|
| meta-llama/Llama-3.1-8B-Instruct | 8.0B | 4.0 GB | fits | 211 tok/s | 36 tok/s | 72 tok/s |
| Qwen/Qwen3-14B | 14.8B | 7.4 GB | fits | 123 tok/s | 21 tok/s | 42 tok/s |
| openai/gpt-oss-20b | 20.9B (4.2B) | 13.8 GB | fits | 363 tok/s | 62 tok/s | 124 tok/s |
| Qwen/Qwen3-30B-A3B | 30.5B (3.4B) | 15.3 GB | fits | 433 tok/s | 74 tok/s | 148 tok/s |
| Qwen/Qwen3-32B | 32.8B | 16.4 GB | fits | 58 tok/s | 10 tok/s | 20 tok/s |
| meta-llama/Llama-3.3-70B-Instruct | 70.6B | 35.3 GB | no (needs 44 GB) | no (needs 44 GB) | 5 tok/s | 10 tok/s |
| openai/gpt-oss-120b | 116.8B (5.8B) | 65.2 GB | no (needs 75 GB) | no (needs 75 GB) | no (needs 90 GB) | 105 tok/s |
| Qwen/Qwen3-235B-A22B | 235.1B (22.2B) | 117.5 GB | no (needs 135 GB) | no (needs 135 GB) | no (needs 161 GB) | no (needs 161 GB) |

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).
