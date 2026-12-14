#!/bin/bash
# Usage from the verified library root: bash mac/build.sh WORKSPACE DESTINATION.app
set -euo pipefail
umask 077
code="${1:?Provide the verified workspace code.}"
out="${2:?Choose a new .app destination.}"
here="$(cd "$(dirname "$0")" && pwd -P)"
if [[ "$out" != *.app || -e "$out" || -L "$out" ]]; then
  echo "Choose an unused .app destination." >&2
  exit 1
fi
args=()
bundle="local.projectcommandcenter.mac"
if [[ "${3:-}" == "--smoke" ]]; then
  [[ -f .synthetic-test && -f test-home/.codex/state_5.sqlite ]] || exit 1
  args=(-D NATIVE_SMOKE "$here/../tests/NativeSmoke.swift")
  bundle="local.projectcommandcenter.tests"
fi
python3 -B scan_library.py --prepare --workspace "$code"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/cc-mac-build.XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT
app="$tmp/Command Center.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
python3 -B - "$app/Contents/Info.plist" "$code" "$bundle" <<'PY'
import pathlib, plistlib, sys
path, code, identifier = sys.argv[1:]
plist = dict(CFBundleIdentifier=identifier, CFBundleName="Command Center",
             CFBundleDisplayName="Command Center", CFBundleVersion="1",
             CFBundleShortVersionString="1.0", CFBundlePackageType="APPL",
             CFBundleExecutable="CommandCenter", CFBundleIconFile="CommandCenter",
             CFBundleInfoDictionaryVersion="6.0", NSHighResolutionCapable=True,
             NSPrincipalClass="NSApplication", LSMinimumSystemVersion="13.0",
             LSMultipleInstancesProhibited=True, NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
             NSRemovableVolumesUsageDescription="Open your saved Command Center library and its linked files.",
             NSDocumentsFolderUsageDescription="Read the project folders you linked to Command Center.",
             NSDesktopFolderUsageDescription="Read the project folders you linked to Command Center.",
             NSDownloadsFolderUsageDescription="Open files you choose to import into Command Center.",
             LibraryRoot=str(pathlib.Path.cwd().resolve()), LibraryWorkspace=code)
with open(path,"xb") as f:
    plistlib.dump(plist, f)
PY
bash "$here/icon-build.sh" "$app/Contents/Resources"
xcrun swiftc -parse-as-library -swift-version 5 -O -module-cache-path "$tmp/cache" \
    -target "$(uname -m)-apple-macosx13.0" "$here/main.swift" "$here/LibraryService.swift" \
    ${args[@]+"${args[@]}"} -o "$app/Contents/MacOS/CommandCenter"
codesign --sign - --timestamp=none --force "$app"
codesign --verify --strict "$app"
ditto --norsrc "$app" "$out"
codesign --verify --strict "$out"
echo "Built and verified Command Center."
