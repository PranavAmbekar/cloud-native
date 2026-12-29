# What AI costs in five industries, computed

Generated 2026-12-29 by `examples/industry_sizing.py` with llm-gpu-memory 0.5.0, from each model's live Hugging Face config. GPU prices: cheapest listed on-demand, checked 2026-12-20; buying or reserving GPUs costs much less per hour. Peak concurrency is an assumption in each scenario: change it and re-run. GPU cost only: no staff, storage or network.

## Software: a coding assistant for 500 engineers

Code needs long context: 32K tokens holds several files and the conversation.

- Who: 500 engineers; at the busiest hour 1 in 5 has a request in flight
- Model: `Qwen/Qwen3-Coder-30B-A3B-Instruct` (30.5B params, 3.4B active), weights bf16, 32,768-token conversations
- Hardware: 1 x server of 8 x H100-80GB (8 GPUs), 100 conversations per server
- Speed: about 42 tokens/s per person at that load (upper bound)
- GPU cost: $36.72 an hour, $26,806 a month, $53.61 per person per month
- GPU power: 5,600 W at rated maximum; 0.37 kWh per 1M output tokens

## Banking: a support assistant for 1 million customers, on-premises

Customer data can't leave the bank, so it runs on the bank's own GPUs.

- Who: 1,000,000 customers; 2,000 chats open at the busiest moment
- Model: `meta-llama/Llama-3.3-70B-Instruct` (70.6B params), weights fp8, 8,192-token conversations
- Hardware: 11 x server of 8 x H100-80GB (88 GPUs), 182 conversations per server
- Speed: about 29 tokens/s per person at that load (upper bound)
- GPU cost: $403.92 an hour, $294,862 a month, $0.29 per person per month
- GPU power: 61,600 W at rated maximum; 0.30 kWh per 1M output tokens

## Manufacturing: an offline maintenance-manual assistant on one small GPU

Offline: one 72 W L4 card in a box at the factory. The question is how many technicians it serves.

- Who: a plant's technicians, no internet on the floor
- Model: `Qwen/Qwen2.5-7B-Instruct` (7.6B params), weights int8, 16,384-token conversations
- Hardware: 1 x server of 1 x L4 (1 GPU), 12 conversations per server
- Speed: about 10 tokens/s per person at that load (upper bound)
- GPU cost (cloud on-demand equivalent; this box would be bought): $0.81 an hour, $588 a month
- GPU power: 72 W at rated maximum; 0.17 kWh per 1M output tokens

## Healthcare: private note summaries for 300 doctors

Patient notes stay in the hospital: an open model on its own server, long notes (16K tokens).

- Who: 300 doctors; 60 summarising at once at shift change
- Model: `openai/gpt-oss-120b` (116.8B params, 5.8B active), weights published, 16,384-token conversations
- Hardware: 1 x server of 2 x H100-80GB (2 GPUs), 60 conversations per server
- Speed: about 44 tokens/s per person at that load (upper bound)
- GPU cost: $9.18 an hour, $6,701 a month, $22.34 per person per month
- GPU power: 1,400 W at rated maximum; 0.15 kWh per 1M output tokens

## Retail: an order and FAQ chatbot for an online shop

Short chats (4K tokens) with a small model on the cheapest cloud GPU.

- Who: a shop with 20,000 visitors a day; 40 chats open at peak
- Model: `Qwen/Qwen3-4B-Instruct-2507` (4.0B params), weights bf16, 4,096-token conversations
- Hardware: 1 x server of 2 x L4 (2 GPUs), 40 conversations per server
- Speed: about 11 tokens/s per person at that load (upper bound)
- GPU cost: $1.61 an hour, $1,175 a month
- GPU power: 144 W at rated maximum; 0.09 kWh per 1M output tokens

Speeds are upper bounds from memory bandwidth (60% of peak) with every conversation at full length; real chats are shorter, so the same hardware usually serves more people. Measure your own endpoint with [llm-slo](../../llm-slo/) before launch.

Built by [Pranav Ambekar](https://www.linkedin.com/in/pranav-a-a029921b1/).
