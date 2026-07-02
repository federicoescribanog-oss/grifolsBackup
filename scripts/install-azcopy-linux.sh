#!/usr/bin/env bash
set -euo pipefail

INSTALL_DIR="${1:-$HOME/.local/bin}"
mkdir -p "$INSTALL_DIR"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

curl -L "https://aka.ms/downloadazcopy-v10-linux" -o "$TMP_DIR/azcopy.tar.gz"
tar -xzf "$TMP_DIR/azcopy.tar.gz" -C "$TMP_DIR"
AZCOPY_BIN="$(find "$TMP_DIR" -type f -name azcopy | head -n 1)"
install -m 0755 "$AZCOPY_BIN" "$INSTALL_DIR/azcopy"
"$INSTALL_DIR/azcopy" --version

echo "AzCopy instalado en $INSTALL_DIR/azcopy"
echo "Asegurate de que $INSTALL_DIR esta en PATH."
