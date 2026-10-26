# Production recipe

Frozen values live in `configs/production.json`; engine configuration in
`config/config.toml`; serving flags in `scripts/start.sh`. Change a value in one
place and record why in an evidence report.

## Why these choices

**Flare, not vLLM.** Flare targets SM120/SM121 only and supports a curated model
set. Qwen3.8-Flash is a first-class TP1 recipe with prepared CUDA graphs and a
Rust runtime, which is the point on a single Spark: no Python in the serving
path, no runtime compilation.

**`--autotune-effort off`.** The pinned Flare ref offers `off/default/audit`,
but the pinned `flashinfer 0.7.1` enum accepts only `off/low/medium/high/max`.
`default` and `audit` raise `ValueError`, so preparation uses `off`, which
selects heuristic kernels without autotune races. This is a documented
deviation from the recipe default; compare kernel timing before treating the
package as performance-representative.

**TP1, 32 prepared requests.** The recipe captures batch buckets through 32 and
supports up to 64. Serving is capped at 32 (`[defaults] max_concurrency`) to keep
KV backing predictable on 121 GiB shared DRAM.

**`--kv-cache-limit context`.** Caps useful KV history at one prepared 262,144-token
context instead of filling all available memory. On unified memory, an
unbounded pool competes with the page cache, the PLE row cache and the OS. Switch
to `memory` only with measured headroom.

**`[memory] reserve = "4G"`.** Preparation records it as the serving reserve and
`flare run` applies it, leaving 4 GiB outside Flare's budget for the OS and
transient host allocations. `--memory-limit` replaces it when set.

**Disk-backed PLE table.** The 26.8 GiB embedding table would not fit beside
73.5 GiB of device weights, graphs and KV in RAM. Disk storage streams compact
rows; the 1 GiB host row cache is the unified-memory default on Spark.

**MTP5 plus history drafts.** Five draft tokens with 128 target rows are the
recipe defaults; `--history-drafts` lets shared decoded history augment learned
proposals. Both are measured through `verification_drafts`, `accepted_drafts` and
`verification_rounds`, not assumed.

**Development signing key.** Flare has no unsigned runtime mode. Preparation
writes `config/development-signing-key.pem` and
`config/development-publisher.json`; `state/trust.toml` records acceptance. The
key and profile are gitignored. There is no official publisher identity, and the
disclosure says so.

## Memory envelope (estimates, not measurements)

| Component | Bytes |
|---|---|
| Device weights | 73.5 GiB |
| MTP draft weights | 1.6 GiB |
| Expert-scale expansion | 3.4 GiB |
| Graphs and scratch (TP1) | ~7 GiB |
| PLE row cache | 1 GiB |
| Reserve | 4 GiB |

That leaves roughly 25–30 GiB for KV, continuation rows and allocator slack on a
121 GiB host, before the OS and page cache. The exporter prints the real
inventory per rank; replace this table with measured values after the first
export.

## What requires a re-export

- Concurrency above 32 (batch buckets and graph catalog are captured).
- Prefill chunk other than 4,096.
- Different MTP draft depth or speculative token capacity.
- `--no-mtp`, different KV page layout, or a new Flare ref.
- Any change to the checkpoint revision.

Serving-time-only changes: `--max-concurrency` down, `--kv-cache-limit`,
`--memory-limit`, `--history-drafts`, `--scheduler-policy`, `--mtp-draft-tokens`
down, `--embedding-table-cache-size`.

## Rollback

`scripts/stop.sh` preserves the container. A previous package and container can
be kept side by side by giving `CONTAINER` and `PACKAGE_REL` different values; the
harness reads the live model card, so a rollback is verified the same way.
