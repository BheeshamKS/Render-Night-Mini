#!/usr/bin/env bash
# Build an AppImage from the PyInstaller executable.
# Usage: build_appimage.sh <binary> <version> <output.AppImage>
set -euo pipefail

BINARY="${1:-dist/RenderNightMini}"
VERSION="${2:-dev}"
OUT="${3:-dist/RenderNightMini-${VERSION}-x86_64.AppImage}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ ! -f "$BINARY" ]; then
    echo "Missing executable: $BINARY" >&2
    exit 1
fi

APPDIR="$(mktemp -d)"
trap 'rm -rf "$APPDIR"' EXIT
chmod 0755 "$APPDIR"

mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp "$BINARY" "$APPDIR/usr/bin/RenderNightMini"
chmod +x "$APPDIR/usr/bin/RenderNightMini"
cp "$ROOT/packaging/render-night-mini.desktop" "$APPDIR/render-night-mini.desktop"
cp "$ROOT/packaging/icon.png" "$APPDIR/render-night-mini.png"
cp "$ROOT/packaging/icon.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/render-night-mini.png"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/RenderNightMini" "$@"
EOF
chmod 0755 "$APPDIR/AppRun"

TOOL="${APPIMAGETOOL:-}"
if [ -z "$TOOL" ]; then
    TOOL="$ROOT/build/tools/appimagetool"
fi
RUNTIME="${APPIMAGE_RUNTIME:-}"
if [ -z "$RUNTIME" ]; then
    RUNTIME="$ROOT/build/tools/runtime-x86_64"
fi
mkdir -p "$(dirname "$TOOL")" "$(dirname "$RUNTIME")"
if [ ! -x "$TOOL" ]; then
    echo "Downloading appimagetool..."
    curl -fsSL --retry 3 -o "$TOOL" \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
    chmod +x "$TOOL"
fi
if [ ! -f "$RUNTIME" ]; then
    echo "Downloading AppImage runtime..."
    curl -fsSL --retry 3 -o "$RUNTIME" \
        "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
fi

mkdir -p "$(dirname "$OUT")"
OUT_ABS="$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
# APPIMAGE_EXTRACT_AND_RUN avoids needing FUSE on build machines and CI.
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --runtime-file "$RUNTIME" "$APPDIR" "$OUT_ABS"
echo "Built $OUT"
