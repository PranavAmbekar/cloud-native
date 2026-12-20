"""Page content. Kept in code so the page needs no database."""

SECTIONS = [
    {
        "id": "what",
        "title": "What is AI?",
        "body": [
            "Artificial intelligence is software that learns patterns from data instead of "
            "following rules a person wrote by hand. Show a model millions of examples and it "
            "learns to predict the next word, spot a tumour in a scan or flag a fraudulent payment.",
            "Today's large language models (LLMs) are one kind of AI. They are trained to "
            "predict the next token (a piece of a word) over a huge amount of text. Doing that "
            "well turns out to need a working model of grammar, facts and reasoning.",
        ],
    },
    {
        "id": "changing",
        "title": "How AI is changing the world",
        "body": [
            "Healthcare: models read scans, summarise patient notes and speed up drug discovery.",
            "Software: assistants write, review and explain code, and run whole tasks on their own.",
            "Science: protein-structure prediction turned years of lab work into minutes of compute.",
            "Everyday life: translation, search, customer support and accessibility tools "
            "that read the screen aloud or describe a photo.",
            "The common thread is that work which needed an expert now needs a prompt and "
            "a GPU. That moves the bottleneck from people to compute.",
        ],
    },
    {
        "id": "compute",
        "title": "Why AI is a compute problem",
        "body": [
            "Serving a model means keeping its weights in GPU memory. A 70-billion-parameter "
            "model in 16-bit precision is about 130 GB of weights before it answers anything.",
            "Every conversation also needs a KV cache: the model's working memory for the tokens "
            "it has already seen. It grows with context length and with the number of users "
            "served at once, and it often decides how many GPUs you need.",
            "Generating each new token reads the whole model from memory, so speed is limited "
            "by memory bandwidth more than raw FLOPs. Quantization (8-bit, 4-bit) shrinks the "
            "weights and is the cheapest way to fit a model on fewer cards.",
            "Use the estimator below to see how weights, KV cache and GPU choice add up.",
        ],
    },
    {
        "id": "use",
        "title": "How to use compute well",
        "body": [
            "Right-size: pick the smallest model and lowest precision that meet the quality bar.",
            "Plan in tokens, not requests: one long request can cost a hundred short ones.",
            "Batch: inference servers such as vLLM batch requests continuously to keep GPUs busy.",
            "Scale on queue depth and latency, not GPU utilization, which reads high even when idle work waits.",
            "Use spot or preemptible capacity for batch work, and keep a small on-demand floor for live traffic.",
        ],
    },
]
