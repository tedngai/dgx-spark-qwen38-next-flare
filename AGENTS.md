# Working in this workspace

This repository is an evidence-first serving workspace, not an application. Read
`README.md`, `docs/METHODOLOGY.md` and `docs/PRODUCTION_RECIPE.md` before changing
anything. Flare itself lives in `vendor/`-free Docker images built from the pinned
ref in `configs/production.json`; this repo never vendors or patches it.

## Hard rules

- **No inference without both flags.** `tests/smoke_test.py` and
  `tests/benchmark.py` require `--execute --confirm-idle`. Do not add an implicit
  or default-on path.
- **Evidence is append-only.** Reports are created exclusively under `evidence/`
  with a UTC timestamp. Never edit, rename or delete a report to make a result
  look better. Failed runs stay.
- **Never overwrite a package.** `scripts/prepare-model.sh` refuses an existing
  destination. Moving or deleting a 100 GB package is a deliberate human action.
- **Do not weaken a profile to pass.** `configs/production.json`'s
  `expected_config` is the recipe contract. If the live server differs, record
  the drift and fix the cause (package, flags, capacity) instead.
- **Do not run `sudo`.** The host needs `sudo` for Docker group/runtime setup;
  ask the user to run those commands. Scripts may use `sg docker` (group
  membership without a new login) or passwordless `sudo docker` only as a
  fallback.
- **Pin, do not float.** Changing `engine.ref` or `image.*` invalidates prepared
  kernels and captured graphs. A new ref means a new package and a new baseline.

## Conventions

- Python is standard-library only; tests run with `python3 -B -m unittest
  discover -s tests -v` and must not touch the network, GPU or Docker.
- Shell scripts are `bash` with `set -euo pipefail` and share
  `scripts/lib.sh`; keep new scripts sourcing it.
- JSON evidence keys are stable. Add fields, do not repurpose them.
- Report `null` for an unavailable measurement and explain it in a caveat; never
  substitute zero.
- Keep the reference repo's tone: capacity first, observations separated from
  failures, explicit scope statements.

## Validation before proposing a change

```bash
python3 -B -m unittest discover -s tests -v
python3 tests/validate_setup.py --allow-missing-package
```

Only claim runtime behavior you actually exercised. Preparation, export and
serving require the GPU host and the pinned images; unit tests do not.
