#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
CONFIG_PATH="${1:-$REPO_ROOT/config/onelake-azcopy-config.sample.json}"

"$SCRIPT_DIR/run_onelake_azcopy_backup.sh" --config "$CONFIG_PATH" --validate-only
