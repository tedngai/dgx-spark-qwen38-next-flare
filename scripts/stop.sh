#!/usr/bin/env bash
# Stop the Flare container. The container is preserved by default so it can be
# restarted without re-reading the package from disk.
#
#   scripts/stop.sh            # stop, keep the container
#   scripts/stop.sh --remove   # stop and delete the container
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

resolve_docker
remove=0
for argument in "$@"; do
  case "$argument" in
    --remove) remove=1 ;;
    *) die "Usage: stop.sh [--remove]" ;;
  esac
done

if ! container_exists; then
  log "No container named ${CONTAINER}"
  exit 0
fi

if container_running; then
  log "Stopping ${CONTAINER} (SIGTERM lets native replay drain)"
  "${DOCKER[@]}" stop --time 120 "$CONTAINER" >/dev/null
else
  log "${CONTAINER} is already stopped"
fi

if (( remove )); then
  "${DOCKER[@]}" rm "$CONTAINER" >/dev/null
  log "Removed ${CONTAINER}"
else
  log "Container preserved. Restart with scripts/start.sh"
fi
