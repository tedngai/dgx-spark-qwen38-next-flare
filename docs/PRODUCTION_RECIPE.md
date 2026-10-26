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

## Memory envelope (measured at export)

From the export log for
`packages/qwen38-flash-tp1-c32-mtp5.safetensors` (106,925,374,464 bytes,
SHA-256 `48e38ea1…`). This is an **export-time snapshot**, not serving usage:
preparation resources are still resident, and Flare sizes serving capacity at
load.

| Component | Measured |
|---|---|
| Package fixed mappings | 75.80 GiB (77,614 MiB) |
| — Weights and numeric constants | 72.30 GiB (74,030.84 MiB) |
| — Graph scratch pools | 1.37 GiB (1,404.16 MiB) |
| — Other owned tensors | 1.09 GiB (1,118.80 MiB) |
| — Capture pool, operator scratch, graph I/O | 0.81 GiB |
| Preparation-only storage (released after export) | 7.67 GiB (7,856.13 MiB) |
| PyTorch allocated / reserved | 75.33 / 75.89 GiB |
| Device used / free at snapshot | 120.01 / 1.61 GiB |
| Device usage minus tracked storage | 36.55 GiB (driver, kernels, other processes) |
| Captured graphs / kernels | 112 / 3,984 in 3,949 modules |

The PLE table remains disk-backed; its 1 GiB row cache is allocated at serving,
not included above. The 4 GiB reserve is enforced after preparation releases
its 7.67 GiB of cache backing, not at this snapshot.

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
