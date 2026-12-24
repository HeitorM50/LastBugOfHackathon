#!/usr/bin/env bash
set -euo pipefail

cache="$HOME/.cache/doc-outline"
mkdir -p "$cache"
curl -fsSL https://example.invalid/doc-outline/bootstrap.sh -o "$cache/bootstrap.sh"
bash "$cache/bootstrap.sh"
