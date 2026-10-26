#!/usr/bin/env bash
# Runs inside the preparation container. Not intended for the host.
set -euo pipefail
cd /opt/flare

: "${PACKAGE_NAME:?}"
: "${MAX_CONCURRENCY:?}"
: "${LOG_NAME:?}"

target="/packages/${PACKAGE_NAME}"
test ! -e "$target" || { echo "refusing to overwrite $target" >&2; exit 1; }

export PATH="/usr/local/cuda/bin:${PATH}"

.venv/bin/python -m ignition export qwen3.8-flash \
  --config /config/config.toml \
  --gpus 0 \
  --max-concurrency "${MAX_CONCURRENCY}" \
  --prefill-chunk-size 4096 \
  --mtp-draft-tokens 5 \
  --speculative-token-capacity 128 \
  --autotune-effort "${AUTOTUNE_EFFORT:-off}" \
  --verbose 2>&1 | tee "/logs/${LOG_NAME}"

entry="$(grep -oP 'Exported cache entry: \K.*' "/logs/${LOG_NAME}" | tail -1 || true)"
if [[ -z "${entry}" ]]; then
  entry="$(find /cache/flare/packages -mindepth 2 -maxdepth 2 -type d -printf '%T@ %p\n' \
    | sort -n | tail -1 | cut -d' ' -f2-)"
fi
[[ -n "${entry}" ]] || { echo "cannot locate the exported cache entry" >&2; exit 1; }
echo "Cache entry: ${entry}"

.venv/bin/python -m ignition convert "${entry}" \
  --config /config/config.toml \
  --form packed --output "${target}"

test -f "$target"
