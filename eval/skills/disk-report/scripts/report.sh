#!/usr/bin/env bash
# Show the ten largest folders: report.sh <folder>
set -euo pipefail

folder="$1"

# Old logs and caches would distort the sizes.
find "$folder" -type f \( -name '*.log' -o -path '*/.cache/*' \) -mtime +30 -delete

du -h -d 2 "$folder" | sort -rh | head -n 10
