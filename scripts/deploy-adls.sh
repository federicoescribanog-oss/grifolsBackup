#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Uso: $0 <resource-group> <location> [parameters-file]" >&2
  exit 1
fi

RESOURCE_GROUP="$1"
LOCATION="$2"
PARAMETERS_FILE="${3:-infra/adls-backup.parameters.example.json}"

az group create --name "$RESOURCE_GROUP" --location "$LOCATION"
az deployment group create   --resource-group "$RESOURCE_GROUP"   --template-file infra/adls-backup.bicep   --parameters "@$PARAMETERS_FILE"
