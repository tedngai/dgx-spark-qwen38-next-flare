#!/usr/bin/env bash
# Read-only status: container state, health, model card, metrics, host memory.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

resolve_docker

if ! container_exists; then
  echo "container: absent (${CONTAINER})"
else
  "${DOCKER[@]}" inspect "$CONTAINER" --format \
    'container: {{.State.Status}} oom_killed={{.State.OOMKilled}} restarts={{.RestartCount}} started={{.State.StartedAt}}'
fi

if curl -fsS --max-time 5 "${BASE_URL}/health" >/dev/null 2>&1; then
  echo "health: ok (${BASE_URL})"
  key=""
  [[ -f "$ROOT/secrets/api_key" ]] && key="$(cat "$ROOT/secrets/api_key")"
  python3 - "$BASE_URL" "$key" <<'PY'
import json, sys, urllib.request
base, key = sys.argv[1:3]
def get(path):
    request = urllib.request.Request(base + path)
    if key:
        request.add_header("Authorization", "Bearer " + key)
    return json.load(urllib.request.urlopen(request, timeout=10))
card = get("/v1/models")["data"][0]
flare = card.get("flare") or {}
print("model:", json.dumps({"id": card["id"], "root": card.get("root"),
                            "max_model_len": card.get("max_model_len"),
                            "max_concurrency": flare.get("max_concurrency")}))
metrics = get("/metrics?format=json")
keys = ("active", "pending", "completed", "failed", "free_pages", "total_pages",
        "reused_tokens", "generated_tokens", "draft_steps", "accepted_drafts",
        "verification_drafts", "verification_rounds")
print("metrics:", json.dumps({k: metrics.get(k) for k in keys}))
PY
else
  echo "health: unavailable (${BASE_URL})"
fi

awk '/^(MemTotal|MemAvailable|Cached|SwapTotal|SwapFree):/ {printf "%-14s %8.1f GiB\n", $1, $2/1048576}' /proc/meminfo
if command -v nvidia-smi >/dev/null; then
  nvidia-smi --query-gpu=name,temperature.gpu,utilization.gpu,power.draw \
    --format=csv,noheader 2>/dev/null || true
fi

if container_exists && container_running; then
  echo "recent log:"
  "${DOCKER[@]}" logs --tail 5 "$CONTAINER" 2>&1 | sed 's/^/  /'
fi
