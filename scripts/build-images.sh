#!/usr/bin/env bash
# Build the preparation and serving images at the pinned Flare ref.
#
#   scripts/build-images.sh            # both images
#   scripts/build-images.sh prepare    # preparation only
#   scripts/build-images.sh serve      # serving only
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

resolve_docker
target="${1:-all}"
mkdir -p evidence logs

build() {
  local name="$1" dockerfile="$2" tag="$3"
  log "Building ${name} image ${tag} from ${dockerfile} (Flare ${FLARE_REF})"
  "${DOCKER[@]}" build \
    -f "$dockerfile" \
    -t "$tag" \
    --build-arg "FLARE_REF=${FLARE_REF}" \
    --build-arg "UID=$(id -u)" \
    --build-arg "GID=$(id -g)" \
    docker
  "${DOCKER[@]}" image inspect "$tag" --format '{{.Id}}'
}

record() {
  local tag="$1" image_id
  image_id="$("${DOCKER[@]}" image inspect "$tag" --format '{{.Id}}')"
  python3 - "$tag" "$image_id" "$FLARE_REF" <<'PY'
import datetime, json, sys
from pathlib import Path
tag, image_id, ref = sys.argv[1:4]
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
report = {"schema_version": 1, "kind": "image-build", "tag": tag, "image_id": image_id,
          "flare_ref": ref, "built_at": stamp}
path = Path("evidence") / f"image-build-{tag.replace(':', '-')}-{stamp}.json"
with path.open("x") as stream:
    stream.write(json.dumps(report, indent=2) + "\n")
print(path)
PY
}

case "$target" in
  all) build prepare docker/Dockerfile.prepare "$PREPARE_IMAGE"; record "$PREPARE_IMAGE"
       build serve docker/Dockerfile.serve "$SERVE_IMAGE"; record "$SERVE_IMAGE" ;;
  prepare) build prepare docker/Dockerfile.prepare "$PREPARE_IMAGE"; record "$PREPARE_IMAGE" ;;
  serve) build serve docker/Dockerfile.serve "$SERVE_IMAGE"; record "$SERVE_IMAGE" ;;
  *) die "Usage: build-images.sh [all|prepare|serve]" ;;
esac

log "Done. Images: ${PREPARE_IMAGE}, ${SERVE_IMAGE}"
