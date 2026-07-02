#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 3 ]]; then
  echo "Uso: $0 <storage-account-name> <container-name> <config-json-path> [blob-name]" >&2
  exit 1
fi

STORAGE_ACCOUNT="$1"
CONTAINER="$2"
CONFIG_PATH="$3"
BLOB_NAME="${4:-onelake-azcopy-config.json}"

az storage blob upload   --account-name "$STORAGE_ACCOUNT"   --container-name "$CONTAINER"   --name "$BLOB_NAME"   --file "$CONFIG_PATH"   --overwrite true   --auth-mode login
