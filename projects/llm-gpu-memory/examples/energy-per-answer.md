# How much electricity one AI answer uses

Generated 2026-12-29 by `examples/energy_per_answer.py` with llm-gpu-memory 0.5.0. One answer = 500 output tokens; each user holds an 8,192-token conversation. GPU energy at rated board power (H100 and H200: 700 W), on the fewest GPUs that hold the users. Load = how busy the GPUs are on average: idle time is billed to the answers that do run.

| Case | GPUs | Wh per answer, always busy | at 30% busy | at 10% busy |
|---|---|--:|--:|--:|
| Llama 3.1 8B, 1 user | 1 x H100-80GB | 0.83 | 2.76 | 8.29 |
| Llama 3.1 8B, 32 users | 1 x H100-80GB | 0.08 | 0.25 | 0.76 |
| Llama 3.3 70B fp8, 1 user | 2 x H100-80GB | 3.54 | 11.81 | 35.42 |
| Llama 3.3 70B fp8, 32 users | 4 x H100-80GB | 0.24 | 0.79 | 2.36 |
| gpt-oss 120B, 1 user | 1 x H100-80GB | 0.17 | 0.57 | 1.70 |
| gpt-oss 120B, 64 users | 2 x H100-80GB | 0.06 | 0.19 | 0.58 |
| DeepSeek V3.2, 1 user | 8 x H200 | 1.41 | 4.70 | 14.10 |
| DeepSeek V3.2, 64 users | 8 x H200 | 0.34 | 1.12 | 3.37 |

Rated power is the most a GPU draws; real draw while decoding is often lower, and a server adds CPU, memory, network and cooling on top (a data center's PUE is typically 1.1-1.6x). Prompt processing (prefill) is not counted. Speeds are bandwidth-bound upper bounds, so these are lower bounds on time and upper bounds on power: treat them as estimates of the right size, not measurements.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).
