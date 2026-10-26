# DGX Spark — Qwen3.8-Flash on Flare

Evidence-first workspace for serving **Qwen3.8-Flash-Next** with
[NVIDIA Flare](https://github.com/NVIDIA/flare-local-inference) on **one DGX
Spark (GB10, SM121, 121 GiB unified memory)**.

Status: **not prepared and not measured on this host.** Every number in this
repository must come from a report under `evidence/`; there are none yet.

Flare is a research prototype with a curated model set. Qwen3.8-Flash is one of
its TP1 recipes: NVFP4 weights, FP8 KV pages, a learned MTP drafter, and a
26.8 GiB PLE embedding table read from disk by default. Preparation tunes
kernels, compiles forwards and captures CUDA graphs; serving then runs from a
Rust binary with no Python and no CUDA toolkit.

## Production recipe (measured)

| Setting | Value |
|---|---|
| Model | `nvidia/Qwen3.8-Flash-Next-FP4-Local` @ `b9ce18a…` |
| Served id | `qwen3.8-flash` |
| Engine | Flare @ `3267c05…` (research prototype) |
| Parallelism | TP1, one GB10 |
| Context | 262,144 tokens (prepared), prompt + output |
| Prepared requests | 32 concurrent, 4,096-token prefill chunks |
| Speculation | MTP, 5 draft tokens, 128 target rows, history drafts on |
| Embedding table | PLE, 26.8 GiB, disk-backed, 1 GiB row cache |
| KV budget | `--kv-cache-limit context` (one prepared context) |
| Memory reserve | 4 GiB outside Flare's budget |
| API | `http://127.0.0.1:8011/v1`, `/health`, `/metrics` |
| Signing | Local development key, trusted via `state/trust.toml` |

`configs/production.json` is the frozen profile; `config/config.toml` is the
engine configuration. Serving flags are assembled by `scripts/start.sh`.

## Host prerequisites

Docker must reach the GPU. On this host the user is not in the `docker` group and
no NVIDIA runtime is registered, so both need a one-time fix:

```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo usermod -aG docker "$USER"     # log in again afterwards
```

Until then the scripts fall back to passwordless `sudo docker`; without either,
they stop and print the remediation. Check with:

```bash
python3 tests/validate_setup.py --allow-missing-package
```

Preparation also needs ~300 GiB free disk (102 GB checkpoint, cache entry and packed package) and at
least 90 GiB `MemAvailable`. The first export is a multi-hour job.

## Quick start

```bash
cp .env.example .env                 # optional overrides
scripts/build-images.sh all          # CUDA devel prepare image + thin serve image
scripts/prepare-model.sh             # export + convert; hours, one GPU
scripts/accept-publisher.sh          # trust the local development signing key
scripts/start.sh                     # serve and wait for /health
scripts/status.sh

python3 tests/validate_setup.py --expect-running   # contract + serving state, no inference
python3 -B -m unittest discover -s tests -v
```

Then, with an idle service:

```bash
export FLARE_API_KEY="$(cat secrets/api_key)"
python3 -B tests/smoke_test.py --label smoke-interface --execute --confirm-idle
scripts/run-screens.sh --execute --confirm-idle          # staged screens
python3 tests/summarize.py                               # Markdown tables
```

`scripts/stop.sh` stops and preserves the container (restart re-reads nothing);
`--remove` deletes it.

## What the harness measures

- **Interface smoke**: chat, streaming, separated reasoning, tool call, forced
  output count, tokenization, and optional vision.
- **Short decode**: ~1,024 input tokens, 256 forced output tokens, cold and warm
  prefix cache, concurrency 1/2/4/8.
- **Prefill-heavy decode**: 16,384 and 32,768 input tokens at concurrency 1.
- **Long-context retrieval**: 32K/100K/200K prompts with three in-document codes,
  cold cache, concurrency 1.
- **Telemetry**: `/metrics?format=json` for active/pending, KV pages, prefix
  reuse and MTP draft acceptance; `/proc/meminfo` for unified-memory headroom.

TTFT is the first non-empty text delta. Per-token latency is derived from
cumulative usage and is labelled an estimate because speculative decoding emits
several tokens per delta.

## Benchmark results

Measured on 2026-10-26 with the frozen package, one workload per freshly
restarted server. Full tables, telemetry and caveats:
[`docs/RESULTS.md`](docs/RESULTS.md).

| Screen | Result |
|---|---|
| Short decode, 1,024 in / 256 out | 37.4 tok/s at C1, 49.6 at C2, 79.2 at C4, 102.9 at C8 |
| Short-decode TTFT | 0.67 s (C1) to 4.48 s (C8) |
| Prefill-heavy TTFT | 6.3 s at 16K, 12.2 s at 32K |
| Retrieval TTFT | 12.3 s at 32K, 37.4 s at 100K, 76.8 s at 200K |
| Retrieval accuracy | all three codes found in all nine rounds |
| Warm prefix reuse | 0% — warm screens fail their ≥90% gate |
| C4 stability | 3 of 10 rounds aborted the engine; retry passed |

`tests/summarize.py` renders every attempt from `evidence/`, including failures.

## Measurement policy

Capacity-first: work completion, runtime health, token accounting and telemetry
are separate. Queueing and low free memory are reported, not automatic failures,
unless `--policy no-queue` is selected explicitly. Cold prompts carry unique
session markers; warm runs require at least 90% reported prefix reuse. Prompt
sizes are targets — the prepared tokenizer count is recorded for every sample.

Every report is timestamped under `evidence/`, including failed and partial runs.
`production_qualified` stays false: no sustained load, overload, fairness,
coding-quality or external-gateway test is implied.

## Contents

- `config/config.toml`: Flare configuration shared by export and serving.
- `configs/production.json`: frozen model, engine, package and launch profile.
- `configs/workloads.json`: staged screen matrix and deferred work.
- `docker/Dockerfile.prepare`: CUDA 13 devel + Python 3.12 + uv + Rust + pinned Flare.
- `docker/Dockerfile.serve`: upstream-style thin runtime image, configurable UID.
- `scripts/`: build, prepare, trust, start/stop/status and screen runners.
- `tests/common.py`: Flare client, model-card contract, evidence helpers.
- `tests/prompts.py`: seeded prompts with exact token targeting.
- `tests/benchmark.py`: capacity-first decode and retrieval harness.
- `tests/smoke_test.py`: interface smoke.
- `tests/validate_setup.py`: read-only host and service preflight.
- `tests/summarize.py`: Markdown tables from evidence.
- `docs/METHODOLOGY.md`, `docs/RUNBOOK.md`, `docs/PRODUCTION_RECIPE.md`,
  `docs/RESULTS.md`.

## Qualification boundary

- Flare is explicitly not a production engine; it trades breadth for a focused
  serving contract on SM120/SM121.
- The development signing key is local; no official publisher identity exists.
- On Spark, weights, KV, the PLE row cache, compiler workers and the OS share one
  DRAM budget. Sampled `MemAvailable` cannot attribute memory to Flare.
- A 200K retrieval screen is one request, not a long-context guarantee.
- MTP and history-draft acceptance rates are reported, not tuned.
