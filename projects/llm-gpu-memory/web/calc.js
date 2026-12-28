// The llm-gpu-memory formulas, ported line for line from llm_gpu_memory.py.
// Parity with the Python version is checked in CI (web/make_golden.py + web/parity.test.mjs).
import { DATA } from "./data.js";

export const GB = 1e9;
const B = DATA.bytes;

export function kvBytesPerToken(m, kvDtype = "bf16") {
  const width = m.mla_dim ? m.mla_dim : 2 * m.kv_heads * m.head_dim;
  return m.layers * width * B[kvDtype];
}

// One conversation of `context` tokens. Sliding-window layers keep at most `window` tokens.
export function kvBytes(m, context, kvDtype = "bf16") {
  const perLayer = kvBytesPerToken(m, kvDtype) / m.layers;
  return perLayer * ((m.layers - m.sliding_layers) * context + m.sliding_layers * Math.min(context, m.window));
}

export function weightBytes(m, weightsDtype) {
  if (weightsDtype === "published") {
    if (!m.published_bytes) throw new Error(`${m.name}: published checkpoint size unknown; pick a precision`);
    return m.published_bytes;
  }
  return m.params * B[weightsDtype];
}

export function modelFromConfig(name, cfg, params, publishedBytes = null) {
  const c = cfg.text_config || cfg; // multimodal models nest the language model
  const heads = c.num_attention_heads;
  const headDim = c.head_dim || Math.floor(c.hidden_size / heads);
  let mla = 0;
  if (c.kv_lora_rank) mla = c.kv_lora_rank + (c.qk_rope_head_dim || 0);
  // Only an explicit per-layer list counts: Qwen configs carry a sliding_window value but leave it off.
  const sliding = (c.layer_types || []).filter((t) => t === "sliding_attention").length;
  return {
    name,
    params,
    layers: c.num_hidden_layers,
    kv_heads: c.num_key_value_heads || heads,
    head_dim: headDim,
    mla_dim: mla,
    sliding_layers: sliding,
    window: sliding ? c.sliding_window || 0 : 0,
    published_bytes: publishedBytes,
  };
}

export function knownShape(ref) {
  const key = ref.split("/").pop().toLowerCase();
  for (const [k, v] of Object.entries(DATA.knownShapes)) {
    if (key.startsWith(k) || key.startsWith(`meta-${k}`)) return v;
  }
  return null;
}

export function cheapest(gpu, provider = null) {
  const offers = DATA.prices.filter((o) => o.gpu === gpu && (provider === null || o.provider === provider));
  return offers.length ? offers.reduce((a, b) => (b.per_gpu_hour < a.per_gpu_hour ? b : a)) : null;
}

export function plan(m, gpus, gpuGb, context, weightsDtype = "bf16", kvDtype = "bf16", utilization = 0.9, reserveGbPerGpu = 2.0) {
  if (context <= 0 || gpus <= 0) throw new Error("context and gpus must be positive");
  const usable = gpus * gpuGb * utilization;
  const weights = weightBytes(m, weightsDtype) / GB;
  const reserve = gpus * reserveGbPerGpu;
  const budget = usable - weights - reserve;
  const perUser = kvBytes(m, context, kvDtype) / GB;
  const users = budget > 0 ? Math.max(0, Math.floor(budget / perUser)) : 0;
  return { gpus, usable_gb: usable, weights_gb: weights, reserve_gb: reserve, kv_budget_gb: budget, max_users: users };
}

export function speed(m, gpus, bandwidthTbs, users, context, weightsDtype = "bf16", kvDtype = "bf16", efficiency = 0.6) {
  if (users <= 0) return { users: 0, tokens_per_s_per_user: 0, tokens_per_s_total: 0 };
  const bytesPerStep = weightBytes(m, weightsDtype) + users * kvBytes(m, context, kvDtype);
  const stepS = bytesPerStep / (gpus * bandwidthTbs * 1e12 * efficiency);
  return { users, tokens_per_s_per_user: 1 / stepS, tokens_per_s_total: users / stepS };
}

export function cost(perGpuHour, gpus, users, s, load = 1.0) {
  const hourly = perGpuHour * gpus;
  const perUser = users ? (hourly * DATA.hoursPerMonth) / users : null;
  let perM = null;
  if (s && s.tokens_per_s_total > 0 && load > 0) perM = (hourly / (s.tokens_per_s_total * load * 3600)) * 1e6;
  return { usd_per_hour: hourly, usd_per_month: hourly * DATA.hoursPerMonth, usd_per_user_month: perUser, usd_per_million_tokens: perM };
}

// Everything the CLI's main() computes for one model, as plain data.
export function analyse(m, o) {
  const opt = { context: 8192, gpu: "H100-80GB", weights: "bf16", kv: "bf16", utilization: 0.9, reserveGb: 2.0,
    efficiency: 0.6, load: 1.0, users: null, provider: null, price: null, ...o };
  const spec = DATA.gpus[opt.gpu];
  const bandwidth = spec.bandwidth_tbs;
  const offer = opt.price ? null : cheapest(opt.gpu, opt.provider);
  const perGpuHour = opt.price || (offer ? offer.per_gpu_hour : null);
  const plans = DATA.tpSizes.map((n) => plan(m, n, spec.memory_gb, opt.context, opt.weights, opt.kv, opt.utilization, opt.reserveGb));
  const fit = opt.users ? plans.find((p) => p.max_users >= opt.users) || null : null;
  const rows = plans.map((x) => {
    const u = fit === x && opt.users ? opt.users : x.max_users;
    const s = bandwidth && u ? speed(m, x.gpus, bandwidth, u, opt.context, opt.weights, opt.kv, opt.efficiency) : null;
    const c = perGpuHour && u ? cost(perGpuHour, x.gpus, u, s, opt.load) : null;
    return { ...x, users_priced: u, speed: s, cost: c };
  });
  return {
    kv_gb_per_conversation: kvBytes(m, opt.context, opt.kv) / GB,
    recommended_gpus: fit ? fit.gpus : null,
    usd_per_gpu_hour: perGpuHour,
    offer,
    bandwidth_tbs: bandwidth,
    rows,
  };
}
