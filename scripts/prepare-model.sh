#!/usr/bin/env bash
# Prepare and export the Qwen3.8-Flash TP1 runtime package inside the prepare image.
#
# This is the long step: it downloads ~102 GB of checkpoint, tunes kernels,
# compiles forwards and captures CUDA graphs. Expect hours, not minutes.
#
#   scripts/prepare-model.sh                 # export + convert + record
#   scripts/prepare-model.sh --no-hash       # skip the final SHA-256
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

HASH=1
for argument in "$@"; do
  case "$argument" in
    --no-hash) HASH=0 ;;
    *) die "Unknown argument: $argument" ;;
  esac
done

resolve_docker
require_gpu_runtime
require_file "$ROOT/config/config.toml"
require_file "$ROOT/scripts/export-inside.sh"

"${DOCKER[@]}" image inspect "$PREPARE_IMAGE" >/dev/null 2>&1 \
  || die "Prepare image ${PREPARE_IMAGE} is missing. Run scripts/build-images.sh prepare"

[[ -e "$PACKAGE" ]] && die "Package already exists: $PACKAGE. Exports are never overwritten; move or remove it deliberately."

available_kib="$(awk '/MemAvailable/ {print $2}' /proc/meminfo)"
(( available_kib >= 90 * 1024 * 1024 )) || die "Need at least 90 GiB MemAvailable for preparation; have $((available_kib / 1024 / 1024)) GiB"

free_gib="$(df -BG --output=avail "$ROOT" | tail -1 | tr -dc '0-9')"
(( free_gib >= 300 )) || die "Need at least 300 GiB free for checkpoint plus package; have ${free_gib} GiB"

busy="$("${DOCKER[@]}" run --rm --gpus all --entrypoint nvidia-smi "$PREPARE_IMAGE" \
  --query-compute-apps=pid,process_name --format=csv,noheader 2>/dev/null || true)"
[[ -z "$busy" ]] || die "GPU has running compute processes; stop them before preparation: $busy"

mkdir -p cache packages logs state evidence
chmod 700 config state secrets 2>/dev/null || true

stamp_now="$(stamp)"
log_name="export-${stamp_now}.log"
if [[ -n "$("${DOCKER[@]}" ps -a --filter "name=^/flare-prepare$" --format '{{.Names}}')" ]]; then
  die "A container named flare-prepare already exists. Inspect or remove it: ${DOCKER[*]} rm -f flare-prepare"
fi
log "Exporting inside ${PREPARE_IMAGE}; log: logs/${log_name}"
log "Checkpoint: nvidia/Qwen3.8-Flash-Next-FP4-Local (SM121, TP1, 32 requests, MTP5)"

"${DOCKER[@]}" run --rm --name flare-prepare \
  --gpus all --ipc=host \
  --security-opt seccomp=unconfined \
  --ulimit memlock=-1 \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e HF_HOME=/cache/huggingface \
  -e "HF_TOKEN=${HF_TOKEN:-}" \
  -e "PACKAGE_NAME=$(basename "$PACKAGE")" \
  -e "MAX_CONCURRENCY=${MAX_CONCURRENCY}" \
  -e "AUTOTUNE_EFFORT=${AUTOTUNE_EFFORT:-off}" \
  -e "LOG_NAME=${log_name}" \
  -v "$ROOT/config:/config" \
  -v "$ROOT/cache:/cache" \
  -v "$ROOT/packages:/packages" \
  -v "$ROOT/logs:/logs" \
  -v "$ROOT/scripts:/workspace:ro" \
  "$PREPARE_IMAGE" \
  bash /workspace/export-inside.sh

[[ -f "$PACKAGE" ]] || die "Export finished without producing $PACKAGE"
size_bytes="$(stat -c %s "$PACKAGE")"
sha256=""
if (( HASH )); then
  log "Hashing the package (this reads the whole file once)"
  sha256="$(sha256sum "$PACKAGE" | cut -d' ' -f1)"
fi

python3 - "$PACKAGE_REL" "$size_bytes" "$sha256" "$log_name" <<'PY'
import datetime, json, sys
from pathlib import Path
relative, size, sha, log = sys.argv[1:5]
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
record = {
    "schema_version": 1,
    "kind": "package",
    "path": relative,
    "size_bytes": int(size),
    "sha256": sha or None,
    "export_log": log,
    "prepared_at": stamp,
}
text = json.dumps(record, indent=2) + "\n"
Path("state/package.json").write_text(text)
evidence = Path("evidence") / f"package-{stamp}.json"
with evidence.open("x") as stream:
    stream.write(text)
print(json.dumps(record, indent=2))
print(f"Evidence: {evidence}")
PY

require_file "$ROOT/config/development-publisher.json" "preparation should have written the development publisher profile"
log "Next steps:"
log "  1. scripts/accept-publisher.sh   # trust the local development signing key"
log "  2. scripts/start.sh              # serve the package"
log "  3. python3 tests/validate_setup.py"
