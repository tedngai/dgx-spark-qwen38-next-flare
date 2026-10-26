# Results and experiment history

## 2026-10-26 — served and screened

- Exported `packages/qwen38-flash-tp1-c32-mtp5.safetensors` (99.58 GiB,
  SHA-256 `48e38ea1…`), signed it with the local development key and served it
  as `qwen3.8-flash` on `127.0.0.1:8011`.
- `tests/validate_setup.py --hash-package --expect-running` passes with zero
  profile drift; interface and vision smoke both pass.
- **24 offline unit tests pass** after the 200K tokenizer-probe fix.
- Short decode: 37.4 / 49.6 / 79.2 / 102.9 tok/s at C1 / C2 / C4 / C8.
- Prefill TTFT: 6.3 s at 16K, 12.2 s at 32K. Retrieval TTFT: 12.3 / 37.4 /
  76.8 s at 32K / 100K / 200K; all codes found.
- Known limits: no warm prefix reuse (0%), one intermittent C4 abort (3 of 10
  rounds), and a snapshot pool that fills after about 25 completed requests.
  Details and reports are below.

## 2026-10-25 — setup only, no inference

- Created this workspace for **Qwen3.8-Flash-Next** on one DGX Spark (GB10,
  SM121, 121 GiB unified memory) with Flare at `3267c05…`.
- Recorded the frozen serving contract in `configs/production.json` and the
  staged screen matrix in `configs/workloads.json`.
- Built the Dockerfiles, start/stop scripts, Flare client, prompt generator,
  smoke test, benchmark harness, setup validator and summarizer.
- **21 offline unit tests pass** (`python3 -B -m unittest discover -s tests -v`).
  They cover token targeting, stream accounting, queue policy, memory parsing,
  evidence immutability and secret scrubbing; they send no inference.
- No checkpoint was downloaded, no image was built, no package was exported and
  no request was sent. There are **no benchmark results** in this repository.

### Host blockers (2026-10-25)

`python3 tests/validate_setup.py --allow-missing-package` reports:

| Check | State |
|---|---|
| GPU | **PASS** — `NVIDIA GB10`, driver `580.159.03` |
| Disk | **PASS** — 839 GiB free (preparation needs ≥300 GiB) |
| Unified memory | **PASS** — 118.5 GiB `MemAvailable` (preparation needs ≥90 GiB) |
| Port 8011 | **PASS** — free |
| Docker API | **FAIL** — `permission denied` on `/var/run/docker.sock`; `atadmin` is not in the `docker` group |
| NVIDIA container runtime | **UNVERIFIED** — no `/etc/docker/daemon.json` and no `/etc/cdi` spec |
| Serve image | **FAIL** — not built |
| Package | absent (expected before preparation) |

Remediation, run by the user (the workspace does not run `sudo`):

```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo usermod -aG docker "$USER"     # log out and back in
```

Then confirm:

```bash
docker run --rm --gpus all nvidia/cuda:13.0.3-base-ubuntu24.04 nvidia-smi
python3 tests/validate_setup.py --allow-missing-package
```

### Update — Docker prerequisite resolved (2026-10-25)

The user ran the three commands above. `/etc/docker/daemon.json` now registers
`nvidia-container-runtime`, the daemon restarted, and `atadmin` is in the
`docker` group. The user's existing shell still reported `permission denied`
because group membership applies at login; a GPU container run through
`sg docker` succeeded (`NVIDIA GB10`, driver `580.159.03`, no processes).

`tests/validate_setup.py` and `scripts/lib.sh` now fall back to `sg docker`
before passwordless `sudo`, so the workspace can build and serve without a new
login. After logging out and back in, the fallback becomes unnecessary.

Re-run:

```bash
python3 tests/validate_setup.py --allow-missing-package
```

Result: Docker **PASS** (`nvidia` runtime registered), GPU **PASS**, disk
838.9 GiB, memory 118.5 GiB, port 8011 free. Only the unbuilt serve image
fails, as expected before `scripts/build-images.sh`.

## How to fill this document

Run the stages in `docs/RUNBOOK.md`. Each command writes an append-only report
under `evidence/`; `python3 tests/summarize.py` renders the tables below. Paste
the rendered rows here with the report filenames, and keep failed runs in the
history rather than deleting them.

The summarizer lists every attempt, including retries and aborted runs. The
tables below select one report per row; where the canonical attempt failed, the
row names the `-retry` or `-clean` label and the failure stays in *Excluded or
failed runs*.

```bash
scripts/build-images.sh all
scripts/prepare-model.sh
scripts/accept-publisher.sh
scripts/start.sh
python3 tests/validate_setup.py --hash-package --expect-running

python3 -B tests/smoke_test.py --label smoke-interface --execute --confirm-idle
python3 -B tests/smoke_test.py --label smoke-vision --vision --execute --confirm-idle
scripts/run-screens.sh --execute --confirm-idle
python3 tests/summarize.py
```

## Artifacts

### Image builds

| Image | Image ID | Flare ref | Built (UTC) |
|---|---|---|---|
| `flare-qwen38-prepare:3267c05` | `sha256:1efcf7c0a693` | `3267c05…` | `20261026T001343.719214Z` |
| `flare-qwen38-serve:3267c05` | `sha256:84508a422576` | `3267c05…` | `20261026T001457.068785Z` |

Both images were built on the Spark. Inside the prepare image,
`torch 2.14.1+cu132` reports CUDA available on `NVIDIA GB10` with capability
`(12, 1)`, and the checkout is the pinned `3267c05…` commit. The serve image is
129 MB; the prepare image is 16.1 GB.

### Runtime package

| Package | Size (GiB) | SHA-256 | Prepared (UTC) |
|---|---:|---|---|
| `packages/qwen38-flash-tp1-c32-mtp5.safetensors` | 99.58 | `48e38ea1cd5cc54507595b7d3556ca4b3b5c32bcdbca6ada2a6feab918693dc4` | `20261026T011153.103561Z` |

Export snapshot: 120.01 GiB device used / 1.61 GiB free, 75.80 GiB package
fixed mappings, 112 graphs, 3,984 kernels. The measured breakdown replaces the
estimate table in `docs/PRODUCTION_RECIPE.md`.

### Serving state (measured)

`python3 tests/validate_setup.py --hash-package --expect-running` passed every
check: package SHA-256 matched, the served profile showed no drift, `/health`
was ready, and the container ran with 0 restarts and no OOM kill.

| Observation | Measured |
|---|---|
| Served name / checkpoint | `qwen3.8-flash` / `nvidia/Qwen3.8-Flash-Next-FP4-Local` |
| Context / concurrency / prefill chunk | 262,144 tokens / 32 / 4,096 |
| Allocate model memory | 75.8 GiB GPU, 0.0 GiB host |
| Load weights | 72.7 GiB |
| Cache plan | 79.72 GiB loaded, 25.41 GiB budget, 4 GiB reserve |
| KV allocation | 7.3 GiB, 264,192 tokens, 64-token pages, 29 snapshot slots |
| PLE table | disk-backed, 1,024 MiB row cache |
| Host `MemAvailable` while serving | ~30 GiB |
| Ready after start | ~26 s |

## Interface smoke

| Label | Chat | Stream | Reasoning | Tools | Forced | Vision | Passed |
|---|---|---|---|---|---|---|---|
| `smoke-interface` | pass | pass | pass | pass | pass | — | yes |
| `smoke-vision` | pass | pass | pass | pass | pass | pass | yes |

Reports: `evidence/smoke-interface-20261026T011620.439912Z.json` and
`evidence/smoke-vision-20261026T011626.335513Z.json`. Vision is only expected
when the package was prepared with the vision graphs (the Qwen3.8 recipe
declares up to four images). Reasoning is expected with the default thinking
template; benchmark rounds disable it deliberately.

## Short decode (1,024 input / 256 forced output)

Every run started from a freshly restarted container (empty snapshot pool) and
used a fresh prompt set. Aggregate throughput is completion tokens divided by
elapsed time for the request.

| Label | Mode | Cache | C | Prompt | Out | Rounds | Median aggregate tok/s | TTFT p50 | Passed |
|---|---|---|---|---|---|---|---|---:|---|
| `short-c1-cold-20261026` | decode | cold | 1 | 1,024 | 256 | 3 | 37.35 | 0.665 s | yes |
| `short-c2-cold-20261026` | decode | cold | 2 | 1,024 | 256 | 3 | 49.60 | 1.238 s | yes |
| `short-c4-cold-20261026` † | decode | cold | 4 | 1,024 | 256 | 3 | 79.17 | 2.188 s | yes |
| `short-c8-cold-20261026` | decode | cold | 8 | 1,024 | 256 | 3 | 102.94 | 4.484 s | yes |
| `short-c1-warm-20261026` | decode | warm | 1 | 1,024 | 256 | 3 | 34.82 | 0.560 s | no (reuse 0%) |
| `short-c2-warm-20261026` | decode | warm | 2 | 1,024 | 256 | 3 | 56.09 | 1.392 s | no (reuse 0%) |
| `short-c4-warm-20261026` | decode | warm | 4 | 1,024 | 256 | 3 | 78.88 | 2.344 s | no (reuse 0%) |
| `short-c8-warm-20261026` | decode | warm | 8 | 1,024 | 256 | 3 | 101.86 | 5.190 s | no (reuse 0%) |

† The first C4 attempt aborted the engine in round 2; this row is the retry
after a restart
(`evidence/short-c4-cold-20261026-retry-20261026T012805.453562Z.json`). The
abort is described under *Excluded or failed runs*.

Aggregate throughput rises from 37.4 to 102.9 tok/s between C1 and C8 (2.75×),
while TTFT grows from 0.67 to 4.48 s and per-request latency rises. Warm runs
reach similar throughput but fail their ≥90% prefix-reuse gate; no reuse was
observed (`cached_tokens` 0).

## Prefill-heavy decode

| Label | Mode | Cache | C | Prompt | Out | Rounds | Median aggregate tok/s | TTFT p50 | Passed |
|---|---|---|---|---|---|---|---|---:|---|
| `prefill-16384-c1-cold-20261026` | decode | cold | 1 | 16,384 | 256 | 3 | 19.73 | 6.321 s | yes |
| `prefill-32768-c1-cold-20261026` | decode | cold | 1 | 32,768 | 256 | 3 | 13.47 | 12.161 s | yes |

TTFT scales with prompt length: 6.3 s at 16K and 12.2 s at 32K, about
0.37 ms per prompt token in both cases. The aggregate rate falls because the
same 256 output tokens are spread over a longer prefill.

## Long-context retrieval

| Label | Mode | Cache | C | Prompt | Out | Rounds | Median aggregate tok/s | TTFT p50 | Passed |
|---|---|---|---|---|---|---|---|---:|---|
| `retrieval-32768-c1-cold-20261026` | retrieval | cold | 1 | 32,768 | 512 | 3 | 1.53 | 12.317 s | yes |
| `retrieval-100000-c1-cold-20261026` | retrieval | cold | 1 | 100,000 | 512 | 3 | 0.66 | 37.394 s | yes |
| `retrieval-200000-c1-cold-20261026` | retrieval | cold | 1 | 200,000 | 512 | 3 | 0.25 | 76.815 s | yes |

Retrieval passes only when all three in-document `ACCESS CODE` values appear in
the answer. All nine rounds (three sizes × three rounds) returned all three
codes. The answers are short (15–29 tokens), so the aggregate rate is dominated
by prefill; TTFT is the useful number here. Achieved prompts were 32,775,
99,997 and 199,995 tokens against targets of 32K, 100K and 200K.

The first 200K attempts were rejected before inference because the prompt
fitter's tokenizer probe crossed the 262,144-token context and the server
answered 400 instead of a count. `tests/benchmark.py` now treats that specific
rejection as "above any target" and backs the fit off; the 100K and 200K rows
above are the clean reruns on a quiet server.

## Telemetry and caveats

From each selected report's `metrics.summary` and `memory` blocks.

| Label | Peak active | Min free pages | Draft acceptance | Avg depth | Min `MemAvailable` | Max swap |
|---|---:|---:|---:|---:|---:|---:|
| `short-c1-cold` | 1 | 3,778 | 0.701 | 1.50 | 30.04 GiB | 13.4 MiB |
| `short-c2-cold` | 2 | 3,460 | 0.632 | 1.08 | 30.04 GiB | 13.4 MiB |
| `short-c4-cold` | 4 | 2,318 | 0.590 | 2.00 | 29.68 GiB | 29.3 MiB |
| `short-c8-cold` | 8 | 350 | 0.668 | 1.18 | 29.77 GiB | 29.3 MiB |
| `short-c1-warm` | 1 | 3,926 | 0.583 | 1.87 | 29.83 GiB | 29.3 MiB |
| `short-c2-warm` | 2 | 3,630 | 0.561 | 1.90 | 30.05 GiB | 13.6 MiB |
| `short-c4-warm` | 4 | 2,974 | 0.637 | 1.70 | 29.86 GiB | 13.5 MiB |
| `short-c8-warm` | 8 | 1,662 | 0.652 | 1.43 | 30.07 GiB | 13.5 MiB |
| `prefill-16384-c1` | 1 | 3,058 | 0.674 | 1.35 | 30.07 GiB | 13.5 MiB |
| `prefill-32768-c1` | 1 | 2,290 | 0.708 | 1.33 | 30.05 GiB | 13.5 MiB |
| `retrieval-32768-c1` | 2 | 2,171 | 0.873 | 2.62 | 29.99 GiB | 13.5 MiB |
| `retrieval-100000-c1` | 1 | 715 | 0.882 | 2.43 | 29.90 GiB | 13.4 MiB |
| `retrieval-200000-c1` | 1 | 843 | 1.000 | 1.78 | 29.80 GiB | 13.4 MiB |

Field paths: `metrics.summary.peak_active`, `minimum_free_pages`,
`draft_acceptance_fraction`, `average_draft_depth`;
`memory.minimum_mem_available_bytes`, `memory.maximum_swap_used_bytes`;
per-round `warm_cache_verified`.

KV capacity is the dominant state signal. A fresh server has 4,128 pages of 64
tokens. The C8 cold run completed 24 requests and left 350 pages free; C4
completed 12 and left 2,318. That is about **150–160 pages per completed
request**, or ~10K tokens, for a 1,280-token sequence. The startup log reports
29 shared snapshot slots, and 4,128 / 29 ≈ 142 pages per slot, so a completed
request appears to pin roughly one slot. After about 25 completed requests in
one server lifetime, admitting more work requires evicting snapshots. This is a
capacity observation, separate from the C4 abort, which also occurred with
3,226 pages free.

Standing limitations:

- Three-round screens are screening evidence, not stable tails; p95 is omitted
  below 30 samples.
- `MemAvailable` is host-wide and sampled once per second. It cannot attribute
  memory to Flare, the page cache, or another process, and it can miss peaks.
- NVML does not report GB10 VRAM; no `nvidia-smi` memory number is used.
- Queueing and low memory are reported, not failed, unless `--policy no-queue`
  is selected.
- Warm-cache rows measure throughput but fail the reuse gate: this profile
  retains no cross-request prefix cache (see below).
- Retrieval aggregate rates count completion tokens only and are dominated by
  prefill; use TTFT for long-context comparisons.
- `production_qualified` stays false. No sustained load, overload, fairness,
  coding-quality or external-gateway test is implied by these screens.
- The package is signed by a local development key; no official publisher
  identity exists.

## Excluded or failed runs

### 2026-10-25 — preparation attempt 1 (autotune enum)

The checkpoint downloaded successfully (96 GiB in `cache/`), then preparation
failed before export:

```
ValueError: 'default' is not a valid AutotuneEffort
```

The pinned Flare ref accepts `off/default/audit`; the pinned `flashinfer 0.7.1`
accepts `off/low/medium/high/max`. The workspace now passes
`--autotune-effort off` and records the deviation in
`docs/PRODUCTION_RECIPE.md`. No package was produced and no inference was sent.

### 2026-10-25 — preparation attempt 2 (io_uring blocked by seccomp)

With `--autotune-effort off`, preparation reached weight loading and failed:

```
RuntimeError: io_uring bounce initialization failed: Operation not permitted;
check liburing, kernel/container policy and locked-memory limits
```

The host reports `kernel.io_uring_disabled = 0` and unlimited memlock. A direct
`io_uring_setup` probe returns `EPERM` under Docker's builtin seccomp profile
and succeeds with `--security-opt seccomp=unconfined`. Preparation and serving
now use that option; the trade-off is documented in `docs/RUNBOOK.md`.

### 2026-10-25 — preparation attempt 3 (io_uring memlock)

With seccomp unconfined, `io_uring_setup` succeeded but bounce allocation failed:

```
RuntimeError: io_uring bounce initialization failed: Cannot allocate memory;
check liburing, kernel/container policy and locked-memory limits
```

Docker's default container memlock is 8 MiB (`ulimit -l` = 8192). Preparation and
serving now pass `--ulimit memlock=-1`; the host limit is already unlimited.

### 2026-10-26 — C4 screens (invalid bounded token-vector completion)

Three C4 decode rounds aborted the engine; C1, C2 and C8 rounds did not.

- `evidence/short-c4-cold-20261026-20261026T011735.953284Z.json` failed in
  round 2 after two clean rounds. All four streams returned
  `server_error: invalid bounded token-vector completion`; the container
  exited and restarted (`RestartCount=1`). `minimum_free_pages` was **29** of
  4,128.
- `evidence/probe-c4-r3b-20261026T012055.096173Z.json` failed in round 0 with
  1,448 pages free.
- `evidence/short-c4-cold-20261026-20261026T012523.976618Z.json` failed in
  round 1 after four clean requests, with 3,226 pages free.

Three of ten attempted C4 rounds failed, at three different free-page levels.
Page pressure is therefore not a sufficient explanation; the failure is
intermittent.

The message comes from Flare's completion validation
(`helios/src/execution/transport.rs`): a speculative completion whose
`verification_width`, emitted/offered/accepted draft counts, copy mask or token
vector is inconsistent aborts the engine (`Error: Execution(Completion(...))`).
The engine exits rather than returning an admission error. Identifying which
field is out of range needs engine instrumentation that the pinned image does
not expose.

The retry after a restart passed, and the C4 row in the short-decode table is
that retry. Screens restart the container before each run so each one starts
with an empty snapshot pool; every aborted attempt stays in `evidence/`.

### 2026-10-26 — 200K retrieval rejected before inference (harness bug)

The first two 200K retrieval attempts failed before sending a prompt:

```
HTTP 400: prompt exceeds model context; context is limited by the checkpoint
and available cache capacity
```

The prompt fitter doubles candidate sizes until the token count passes the
target. For a 200K target the probe crossed the 262,144-token context first,
and the server correctly rejected the probe instead of counting it. The harness
treated that as fatal. `tests/benchmark.py` now maps that specific rejection to
a count above any target so the fit backs off. The 100K and 200K rows in the
retrieval table are clean reruns after the fix (commit `6f19d35`); both failed
attempts remain in `evidence/`.

### 2026-10-26 — warm-cache screens (no prefix reuse observed)

All eight warm runs (C1/2/4/8, each attempted twice) failed the harness gate:

```
RuntimeError: Warm run did not verify >=90% prefix reuse on every request
```

The warmup pass and the measured rounds send the identical prompt, but
`usage.prompt_tokens_details.cached_tokens` was `0` on every request and the
server's `reused_tokens` counter stayed `0` while `cached_pages` grew. Direct
probes with identical 33-, 2,620-, 6,690- and 10,030-token prompts also
returned `cached_tokens: 0`.

This profile disables host prefix retention (`[prefix_cache] memory = ""` and
`disk_limit = ""` in `config/config.toml`) so DRAM stays with weights and KV.
The GPU snapshot slots did not produce a lookup hit in these runs. Enabling
host retention is a profile change that needs a new memory envelope, so the
warm rows are recorded as failed rather than tuned to pass.
