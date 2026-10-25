# Methodology

## Scope

One DGX Spark (GB10, SM121), one Flare runtime package, one served alias
(`qwen3.8-flash`). The harness screens capacity and interface behavior. It does
not qualify quality, sustained load, fairness or production tails.

## Workload shapes

| Mode | Input | Output | Termination | Purpose |
|---|---|---|---|---|
| `decode` | ~1,024 synthetic tokens (or 16K/32K) | 256 tokens | `ignore_eos` | Forced-output speed, TTFT, aggregate throughput |
| `retrieval` | 32K–200K synthetic tokens | up to 512 tokens | model stop / budget | Prefill cost and in-context retrieval sanity |

Prompts are seeded and generated locally. `tests/prompts.py` targets a token
count with the **prepared tokenizer** via `POST /v1/completions` with
`max_tokens: 0` (no GPU submission), using monotone sentence and clause searches.
The achieved count is recorded; the requested count is a target, not a claim.

Benchmark rounds disable thinking (`chat_template_kwargs.enable_thinking=false`)
so the forced-output and retrieval budgets measure serving, not reasoning length.
Reasoning is exercised separately by the interface smoke.

Cold prompts begin with a per-round session marker so no shared prefix can form.
Warm runs reuse one prompt-set identifier and require
`prompt_tokens_details.cached_tokens >= 90%` of the measured prompt length on
every request; failing that aborts the round.

Retrieval prompts embed three unique `ACCESS CODE` lines at 20%, 55% and 85% of
the document and ask for all of them. A missing code fails the sample before load
increases.

## Measurement definitions

- **TTFT** — time from request write to the first non-empty text delta
  (`content`, `reasoning_content` or `reasoning_text`). Role chunks, keepalives
  and empty UTF-8 deltas do not count.
- **Completion tokens** — final `usage.completion_tokens` with
  `stream_options.include_usage`. Event counts are never used as token counts.
- **Per-request decode rate** — `(tokens_last - tokens_first) / (t_last - t_first)`
  from cumulative usage (`continuous_usage_stats`). Speculative rounds emit
  several tokens per delta, so this is an **estimate**, not a token-level latency
  distribution.
- **Aggregate throughput** — round completion tokens divided by round wall time.
- **Queueing** — `pending` from `/metrics?format=json`, sampled every 0.2 s. It
  is reported as an observation under `--policy capacity`; `--policy no-queue`
  makes any observed `pending > 0` a failure.
- **Memory** — `MemAvailable`, `Cached`, swap from `/proc/meminfo` once per
  second, plus Flare's `free_pages`/`total_pages`. NVML does not report GB10 VRAM,
  so `nvidia-smi` memory fields are not used.
- **Draft acceptance** — per-run deltas of
  `accepted_drafts / verification_drafts` and
  `verification_drafts / verification_rounds`, measured against the pre-run
  idle snapshot. These are observations about MTP behavior, not pass/fail gates.

## Gates

A round passes when every request completes, token accounting matches the forced
budget, retrieval codes are present, and the model card (context, prepared
concurrency, prefill chunk, served name) is unchanged before and after. A run
passes when all rounds pass. Warnings (queueing, low `MemAvailable`, incomplete
telemetry) are recorded separately.

`production_qualified` is always false. `capacity_passed` means this bounded
workload completed, nothing more.

## Evidence

`schema_version: 1`, `kind: benchmark|smoke|package|image-build`. Each benchmark
report carries the workload arguments, the resolved profile, the server contract
before/after, warmup samples, per-round samples with usage and timing, metric and
memory series summaries, warnings, and an error object for failed runs. Reports
are never overwritten (`open("x")`), and secrets are scrubbed by key name and
token pattern.

## Known limitations

- One-second memory samples can miss peaks; host-wide `MemAvailable` cannot
  attribute memory to Flare.
- p95 is omitted below 30 samples.
- Three-round screens are screening evidence, not stable tails.
- Retrieval measures retrieval, not financial or coding quality.
- Warm-cache verification depends on Flare's reported cached-token accounting.
