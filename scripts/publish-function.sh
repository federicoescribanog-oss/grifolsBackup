#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Uso: $0 <function-app-name>" >&2
  exit 1
fi

FUNCTION_APP_NAME="$1"
(
  cd function_app
  func azure functionapp publish "$FUNCTION_APP_NAME" --python
)
