# Results and experiment history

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

## Interface smoke

| Label | Chat | Stream | Reasoning | Tools | Forced | Vision | Passed |
|---|---|---|---|---|---|---|---|
| _none_ | — | — | — | — | — | — | — |

Vision is only expected when the package was prepared with the vision graphs
(the Qwen3.8 recipe declares up to four images). Reasoning is expected with the
default thinking template; benchmark rounds disable it deliberately.

## Short decode (1,024 input / 256 forced output)

| Label | Mode | Cache | C | Prompt | Out | Rounds | Median aggregate tok/s | TTFT p50 | Passed |
|---|---|---|---|---|---|---|---|---:|---|
| _none_ | decode | cold | — | 1,024 | 256 | 3 | — | — | — |

## Prefill-heavy decode

| Label | Mode | Cache | C | Prompt | Out | Rounds | Median aggregate tok/s | TTFT p50 | Passed |
|---|---|---|---|---|---|---|---|---:|---|
| _none_ | decode | cold | 1 | 16,384 | 256 | 3 | — | — | — |
| _none_ | decode | cold | 1 | 32,768 | 256 | 3 | — | — | — |

## Long-context retrieval

| Label | Mode | Cache | C | Prompt | Out | Rounds | Median aggregate tok/s | TTFT p50 | Passed |
|---|---|---|---|---|---|---|---|---:|---|
| _none_ | retrieval | cold | 1 | 32K / 100K / 200K | 512 | 3 | — | — | — |

Retrieval passes only when all three in-document `ACCESS CODE` values appear in
the answer. A missing code aborts the run before load increases.

## Telemetry and caveats

Fill these from the report JSON; the summarizer does not yet print them.

| Observation | Where |
|---|---|
| Peak `active` / `pending` | `metrics.summary.peak_active` / `peak_pending` |
| Minimum `free_pages` / `total_pages` | `metrics.summary.minimum_free_pages` / `total_pages` |
| MTP draft acceptance (`accepted_drafts / verification_drafts`) | `metrics.summary.draft_acceptance_fraction` |
| Average draft depth | `metrics.summary.average_draft_depth` |
| Minimum `MemAvailable` | `memory.minimum_mem_available_bytes` |
| Swap high-water mark | `memory.maximum_swap_used_bytes` |
| Warm-cache verification (≥90% reuse) | per-round `warm_cache_verified` |

Standing limitations:

- Three-round screens are screening evidence, not stable tails; p95 is omitted
  below 30 samples.
- `MemAvailable` is host-wide and sampled once per second. It cannot attribute
  memory to Flare, the page cache, or another process, and it can miss peaks.
- NVML does not report GB10 VRAM; no `nvidia-smi` memory number is used.
- Queueing and low memory are reported, not failed, unless `--policy no-queue`
  is selected.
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

Two C4 decode runs aborted the engine after earlier runs had succeeded:

- `evidence/short-c4-cold-20261026-20261026T011735.953284Z.json` failed in
  round 2 after two clean rounds. All four streams returned
  `server_error: invalid bounded token-vector completion`; the container
  exited and restarted (`RestartCount=1`). The run's
  `metrics.summary.minimum_free_pages` was **29** of **4,128**.
- `evidence/probe-c4-r3b-20261026T012055.096173Z.json` failed in round 0 on the
  next consecutive C4 run, again with all four streams failing together.

Two of ten C4 rounds failed; C1 and C2 rounds did not. The failure is
intermittent, not a deterministic concurrency limit.

The message comes from Flare's completion validation
(`helios/src/execution/transport.rs`): a speculative completion whose
`verification_width`, emitted/offered/accepted draft counts, mask or token
vector is inconsistent aborts the engine (`Error: Execution(Completion(...))`).
The engine exits rather than returning an admission error.

Page accounting points at snapshot retention rather than live KV: a fresh
server reports 4,128 free pages of 64 tokens, one 1,032-token request consumes
about 177 pages (17 cached), and each additional C4 request about 161 pages.
That is ~10.3K tokens per 1,288-token sequence. The startup log reports 29
shared snapshot slots, and 4,128 / 29 ≈ 142 pages per slot, so a completed
request appears to pin roughly one slot. `ensure_resources` is supposed to
evict snapshots and otherwise return `AdmissionError::Capacity`; the observed
abort is therefore an engine defect under snapshot pressure, not a capacity
policy that the workspace can tune.

Screens after this point restart the container before each run so every screen
starts with an empty snapshot pool. Both aborted runs stay in `evidence/`, and
the retry labels are reported separately.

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
