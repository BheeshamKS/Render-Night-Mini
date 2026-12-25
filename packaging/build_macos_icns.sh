#!/usr/bin/env bash
# Build a .icns file from the 256 px PNG icon (runs on macOS).
# Usage: build_macos_icns.sh <icon.png> <out.icns>
set -euo pipefail

SRC="${1:-packaging/icon.png}"
OUT="${2:-packaging/icon.icns}"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

ICONSET="$STAGE/RenderNightMini.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$SRC" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    double=$((size * 2))
    sips -z "$double" "$double" "$SRC" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$OUT"
echo "Built $OUT"
