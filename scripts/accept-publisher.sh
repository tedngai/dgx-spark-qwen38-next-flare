#!/usr/bin/env bash
# Trust the local development signing key so `flare run` starts unattended.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require_file "$ROOT/config/development-publisher.json" \
  "run scripts/prepare-model.sh first; preparation writes the profile"

python3 "$ROOT/scripts/accept_publisher.py" \
  --publisher "$ROOT/config/development-publisher.json" \
  --trust-store "$ROOT/state/trust.toml" \
  "$@"

log "Trust store: state/trust.toml (mode 600). Keep it out of git."
