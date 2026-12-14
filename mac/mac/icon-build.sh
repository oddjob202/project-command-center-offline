#!/bin/bash
# Render all Dock and menu bar icon sizes from local vector geometry.
set -euo pipefail
cd_root="$(cd "$(dirname "$0")" && pwd)"
dest="${1:?usage: bash mac/icon-build.sh output-directory [preview-file.png]}"
mkdir -p "$dest"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/command-center-icon.XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT
/usr/bin/xcrun swiftc -swift-version 5 -module-cache-path "$tmp/cache" \
  "$cd_root/icon/render.swift" -o "$tmp/render"
"$tmp/render" "$@"
