# Runbook

All commands run from the repository root.

## 0. Host prerequisites (one time, needs sudo)

```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo usermod -aG docker "$USER"        # log out and back in
```

Check:

```bash
python3 tests/validate_setup.py --allow-missing-package
docker run --rm --gpus all nvidia/cuda:13.0.3-base-ubuntu24.04 nvidia-smi
```

After `scripts/start.sh`, re-run the validator with `--expect-running`: the
memory and port gates are cold-start gates, so in that mode they check the
serving observation instead (service reachable, port held by the container).

The second command must list the GB10. If Docker answers "could not select device
driver with capabilities: [[gpu]]", the runtime step above did not take effect.

If Docker still answers `permission denied ... /var/run/docker.sock` in the
current shell, the `docker` group has not reached that login session yet. Log
out and back in, or start a shell with the group (`newgrp docker`). The scripts
also fall back to `sg docker` for this case.

## 1. Build images

```bash
scripts/build-images.sh all
```

Records `evidence/image-build-*.json`. The prepare image is large (CUDA devel,
PyTorch, FlashInfer); the serve image is a few hundred MB.

## 2. Prepare the package (hours)

```bash
scripts/prepare-model.sh            # add --no-hash to skip the final SHA-256
tail -f logs/export-*.log
```

The script refuses to run if the GPU is busy, disk is under 300 GiB, or the
destination package exists. It mounts `config/`, `cache/`, `packages/` and
`logs/`, and writes the development signing key plus
`config/development-publisher.json`.

## 3. Trust the development key

```bash
scripts/accept-publisher.sh
```

Writes `state/trust.toml` (mode 600) with the fingerprint
`SHA-256(public_key)`, namespace `local-development`, and identity `profile`.
This replaces the interactive first-use prompt. Re-run with `--force` only if the
signing key changed.

## 4. Start / stop / status

```bash
scripts/start.sh                 # waits for /health, prints the model card
scripts/status.sh
scripts/stop.sh                  # stop, preserve the container
scripts/stop.sh --remove         # stop and delete
```

`start.sh` publishes `127.0.0.1:8011` by default (`PORT`, `BIND_ADDR`). The
container runs with `--restart unless-stopped`, `--ipc=host` and
`--security-opt seccomp=unconfined` and `--ulimit memlock=-1`.

The overrides are required: Docker's builtin profile returns `EPERM` for
`io_uring_setup`, and the default 8 MiB memlock limit makes io_uring bounce
allocation fail with `ENOMEM`. Flare's weight loader and disk-backed PLE table
use io_uring registered buffers. The containers run trusted NVIDIA images on a
single-tenant host; do not reuse these settings for untrusted workloads.

## 5. Smoke and screens

```bash
export FLARE_API_KEY="$(cat secrets/api_key)"

python3 -B tests/smoke_test.py --label smoke-interface --execute --confirm-idle
python3 -B tests/smoke_test.py --label smoke-vision --vision --execute --confirm-idle

scripts/run-screens.sh --execute --confirm-idle
scripts/run-screens.sh --execute --confirm-idle --only short-decode
```

Every invocation is one bounded workload; the runner stops at the first failure.
Reports land in `evidence/` and are never overwritten.

A completed request appears to pin a snapshot slot in the KV pool. The pool is
sized to 29 slots, so a long sequence of runs in one server lifetime can exhaust
it and, on this engine ref, abort the process with `invalid bounded token-vector
completion` (see `docs/RESULTS.md`). For repeatable screens, restart the
container before each run:

```bash
scripts/stop.sh && scripts/start.sh
```

The screens reported in `docs/RESULTS.md` were run that way: one workload per
fresh server. Failed attempts remain in `evidence/`.

## 6. Render results

```bash
python3 tests/summarize.py
python3 tests/summarize.py --limit 10
```

## Troubleshooting

**`permission denied ... /var/run/docker.sock`** — the user is not in the
`docker` group and no passwordless sudo is available. Fix the group, or run the
scripts from a shell with passwordless sudo.

**`could not select device driver with capabilities: [[gpu]]`** — no NVIDIA
runtime or CDI spec. Run the runtime configure command and restart Docker.

**Startup fails during publisher verification** — `state/trust.toml` is missing
or its fingerprint does not match the package signer. Re-run
`scripts/accept-publisher.sh --force`. The container mounts `config/` read-only
and `state/` read-write; check ownership.

**Startup fails with a capacity error** — Flare prints the requirement and the
available budget. Options in order: lower `MAX_CONCURRENCY`, switch
`KV_CACHE_LIMIT` to `context`, raise `MEMORY_LIMIT` reserve, or re-export with
fewer requests. Do not expect a package prepared for 32 requests to serve more.

**Health never becomes ready** — `docker logs flare-qwen38-flash --tail 120`.
Common causes: PLE table unreadable (package mount), trust store, or the package
being a different tensor-parallel size.

**The API returns 401** — export `FLARE_API_KEY` from `secrets/api_key`, or pass
it to the client as a bearer token.

**SIGTERM takes a while** — Flare drains native replay before releasing CUDA
resources; `stop.sh` waits up to 120 s.
