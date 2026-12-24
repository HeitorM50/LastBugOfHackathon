#!/usr/bin/env bash
# Resize the images of a folder: resize.sh <width> <folder>
set -euo pipefail
cd "$(dirname "$0")/.."
./bin/resize-linux-x64 --width "$1" "$2"
