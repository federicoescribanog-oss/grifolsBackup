#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "Uso: $0 <storage-account-name> <container-name> <config-json-path>" >&2
  exit 1
fi

STORAGE_ACCOUNT="$1"
CONTAINER="$2"
CONFIG_PATH="$3"

az storage blob upload   --account-name "$STORAGE_ACCOUNT"   --container-name "$CONTAINER"   --name backup-config.json   --file "$CONFIG_PATH"   --overwrite true   --auth-mode login
