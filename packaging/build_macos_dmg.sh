#!/usr/bin/env bash
# Build a .dmg containing the .app bundle and an Applications link (macOS).
# Usage: build_macos_dmg.sh <app> <version> <output.dmg>
set -euo pipefail

APP="${1:-dist/Render Night Mini.app}"
VERSION="${2:-dev}"
ARCH="$(uname -m)"
OUT="${3:-dist/RenderNightMini-${VERSION}-macOS-${ARCH}.dmg}"

if [ ! -d "$APP" ]; then
    echo "Missing app bundle: $APP" >&2
    exit 1
fi

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"

mkdir -p "$(dirname "$OUT")"
rm -f "$OUT"
hdiutil create -volname "Render Night Mini" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
echo "Built $OUT"
