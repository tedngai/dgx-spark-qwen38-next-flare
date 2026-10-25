#!/usr/bin/env bash
# Run the staged screen set from configs/workloads.json, one bounded workload at
# a time, stopping at the first failure. Not an unattended matrix runner.
#
#   scripts/run-screens.sh --execute --confirm-idle
#   scripts/run-screens.sh --execute --confirm-idle --only short-decode
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

EXECUTE=0
CONFIRM=0
ONLY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --execute) EXECUTE=1; shift ;;
    --confirm-idle) CONFIRM=1; shift ;;
    --only) ONLY="${2:?--only needs a phase name}"; shift 2 ;;
    *) die "Unknown argument: $1" ;;
  esac
done
(( EXECUTE && CONFIRM )) || die "Refusing to send inference: pass --execute --confirm-idle"
require_file "$ROOT/secrets/api_key" "run scripts/start.sh first"
export FLARE_API_KEY="$(cat "$ROOT/secrets/api_key")"

curl -fsS --max-time 5 "${BASE_URL}/health" >/dev/null || die "Service is not healthy at ${BASE_URL}"

run() {
  local phase="$1"; shift
  if [[ -n "$ONLY" && "$ONLY" != "$phase" ]]; then
    return 0
  fi
  log "=== ${phase} ==="
  python3 -B "$@" || die "Phase ${phase} failed; see evidence/"
}

run smoke tests/smoke_test.py \
  --label "smoke-$(date -u +%Y%m%d)" --execute --confirm-idle

for concurrency in 1 2 4 8; do
  run short-decode tests/benchmark.py \
    --label "short-c${concurrency}-cold-$(date -u +%Y%m%d)" \
    --mode decode --cache cold --concurrency "$concurrency" \
    --prompt-tokens 1024 --output-tokens 256 --rounds 3 \
    --execute --confirm-idle
done

for concurrency in 1 2 4 8; do
  run short-warm tests/benchmark.py \
    --label "short-c${concurrency}-warm-$(date -u +%Y%m%d)" \
    --mode decode --cache warm --concurrency "$concurrency" \
    --prompt-tokens 1024 --output-tokens 256 --rounds 3 \
    --execute --confirm-idle
done

for prompt_tokens in 16384 32768; do
  run prefill-heavy tests/benchmark.py \
    --label "prefill-${prompt_tokens}-c1-cold-$(date -u +%Y%m%d)" \
    --mode decode --cache cold --concurrency 1 \
    --prompt-tokens "$prompt_tokens" --output-tokens 256 --rounds 3 \
    --execute --confirm-idle
done

for prompt_tokens in 32768 100000 200000; do
  run "retrieval-${prompt_tokens}" tests/benchmark.py \
    --label "retrieval-${prompt_tokens}-c1-cold-$(date -u +%Y%m%d)" \
    --mode retrieval --cache cold --concurrency 1 \
    --prompt-tokens "$prompt_tokens" --output-tokens 512 --rounds 3 \
    --execute --confirm-idle
done

log "Screens finished. Render tables with: python3 tests/summarize.py"
