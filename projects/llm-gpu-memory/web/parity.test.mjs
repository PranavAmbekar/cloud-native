// node --test web/parity.test.mjs : the browser formulas must match the Python CLI exactly.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { modelFromConfig, analyse, kvBytesPerToken, knownShape } from "./calc.js";

const cases = JSON.parse(readFileSync(new URL("./golden.json", import.meta.url)));

function close(a, b, path) {
  if (a === null || b === null || typeof a !== "number") return assert.equal(a, b, path);
  assert.ok(Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(b)), `${path}: js ${a} vs python ${b}`);
}

for (const c of cases) {
  test(`${c.model} ${JSON.stringify(c.options)}`, () => {
    const m = modelFromConfig(c.model, c.config, c.params, c.published);
    for (const k of ["layers", "kv_heads", "head_dim", "mla_dim", "sliding_layers", "window", "published_bytes", "experts", "experts_per_token"]) assert.equal(m[k], c.expected.model[k], k);
    close(m.expert_params, c.expected.model.expert_params, "expert_params");
    const r = analyse(m, c.options);
    close(r.active_params, c.expected.active_params, "active_params");
    close(r.utilization, c.expected.utilization, "utilization");
    assert.equal(r.watts, c.expected.watts, "watts");
    close(r.kv_gb_per_conversation, c.expected.kv_gb_per_conversation, "kv_gb");
    assert.equal(r.recommended_gpus, c.expected.recommended_gpus);
    close(r.usd_per_gpu_hour, c.expected.price.usd_per_gpu_hour, "price");
    c.expected.plans.forEach((p, i) => {
      const j = r.rows[i];
      for (const k of ["gpus", "usable_gb", "weights_gb", "reserve_gb", "kv_budget_gb", "max_users", "users_priced"])
        close(j[k], p[k], `plan${i}.${k}`);
      close(j.kwh_per_million_tokens, p.kwh_per_million_tokens, `plan${i}.kwh`);
      for (const grp of ["speed", "cost"]) {
        if (p[grp] === null) { assert.equal(j[grp], null, `plan${i}.${grp}`); continue; }
        for (const k of Object.keys(p[grp])) close(j[grp][k], p[grp][k], `plan${i}.${grp}.${k}`);
      }
    });
  });
}

test("known shapes for gated Llama", () => {
  assert.ok(knownShape("meta-llama/Llama-3.3-70B-Instruct"));
  assert.equal(knownShape("Qwen/Qwen2.5-7B"), null);
  assert.equal(kvBytesPerToken(modelFromConfig("l", knownShape("meta-llama/Llama-3.1-70B"), 70.55e9)), 327680);
});
