#!/usr/bin/env bash
# Start the Flare serving container and wait for /health.
#
#   scripts/start.sh                # create, or start the preserved container
#   BIND_ADDR=0.0.0.0 scripts/start.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

resolve_docker
require_gpu_runtime
require_file "$ROOT/config/config.toml"
require_file "$ROOT/config/development-publisher.json" "run scripts/prepare-model.sh, then scripts/accept-publisher.sh"
require_file "$ROOT/state/trust.toml" "run scripts/accept-publisher.sh"
require_file "$PACKAGE" "run scripts/prepare-model.sh"

"${DOCKER[@]}" image inspect "$SERVE_IMAGE" >/dev/null 2>&1 \
  || die "Serve image ${SERVE_IMAGE} is missing. Run scripts/build-images.sh serve"

mkdir -p secrets state
if [[ ! -f "$ROOT/secrets/api_key" ]]; then
  umask 077
  openssl rand -hex 24 > "$ROOT/secrets/api_key"
  log "Generated serving API key at secrets/api_key"
fi
chmod 600 "$ROOT/secrets/api_key"

if container_exists; then
  if container_running; then
    log "Container ${CONTAINER} is already running"
  else
    log "Starting the preserved container ${CONTAINER}"
    "${DOCKER[@]}" start "$CONTAINER" >/dev/null
  fi
  if wait_for_health "${START_TIMEOUT:-1800}"; then
    log "Ready at ${BASE_URL}"
    exit 0
  fi
  "${DOCKER[@]}" logs --tail 80 "$CONTAINER" || true
  die "Container started but /health never became ready"
fi

if curl -fsS --max-time 2 "${BASE_URL}/health" >/dev/null 2>&1; then
  die "Something already answers ${BASE_URL}/health; stop it before starting ${CONTAINER}"
fi
if ss -ltn "( sport = :${PORT} )" 2>/dev/null | grep -q ":${PORT}"; then
  die "Port ${PORT} is already in use"
fi

args=(
  --config /config/config.toml
  run "/packages/$(basename "$PACKAGE")"
  --gpus 0
  --host 0.0.0.0
  --port 8000
  --served-model-name "$SERVED_NAME"
  --publisher-keys /config/development-publisher.json
  --trust-store /state/trust.toml
  --api-key-file /secrets/api_key
  --max-concurrency "$MAX_CONCURRENCY"
  --kv-cache-limit "$KV_CACHE_LIMIT"
  --embedding-table-storage disk
  --embedding-table-cache-size "${EMBEDDING_CACHE_SIZE:-1GiB}"
  --scheduler-policy "${SCHEDULER_POLICY:-balanced}"
)
if [[ "$HISTORY_DRAFTS" == "1" ]]; then
  args+=(--history-drafts)
else
  args+=(--no-history-drafts)
fi
if [[ -n "$MEMORY_LIMIT" ]]; then
  args+=(--memory-limit "$MEMORY_LIMIT")
fi

log "Starting ${CONTAINER} from ${SERVE_IMAGE} on ${BIND_ADDR:-127.0.0.1}:${PORT} -> :8000"
"${DOCKER[@]}" run -d --name "$CONTAINER" \
  --restart "$RESTART_POLICY" \
  --gpus all --ipc=host \
  --security-opt seccomp=unconfined \
  --ulimit memlock=-1 \
  --user "$(id -u):$(id -g)" \
  -e HOME=/home/flare \
  -p "${BIND_ADDR:-127.0.0.1}:${PORT}:8000" \
  -v "$ROOT/packages:/packages:ro" \
  -v "$ROOT/config:/config:ro" \
  -v "$ROOT/cache:/cache" \
  -v "$ROOT/state:/state" \
  -v "$ROOT/secrets:/secrets:ro" \
  "$SERVE_IMAGE" "${args[@]}" >/dev/null

log "Waiting for /health (loading the package can take several minutes)"
if wait_for_health "${START_TIMEOUT:-1800}"; then
  log "Ready at ${BASE_URL}"
  python3 - "$BASE_URL" "$ROOT/secrets/api_key" <<'PY'
import json, sys, urllib.request
base, key_file = sys.argv[1:3]
request = urllib.request.Request(base + "/v1/models",
                                 headers={"Authorization": "Bearer " + open(key_file).read().strip()})
card = json.load(urllib.request.urlopen(request, timeout=10))["data"][0]
flare = card.get("flare") or {}
print(json.dumps({"id": card["id"], "root": card.get("root"),
                  "max_model_len": card.get("max_model_len"),
                  "max_concurrency": flare.get("max_concurrency"),
                  "prefill_chunk_size": flare.get("prefill_chunk_size")}, indent=2))
PY
  exit 0
fi

"${DOCKER[@]}" logs --tail 120 "$CONTAINER" || true
die "Container did not become healthy. Inspect: ${DOCKER[*]} logs ${CONTAINER}"
