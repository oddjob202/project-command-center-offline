#!/bin/zsh
set -eu
cd -- "${0:A:h}"
umask 077
# The per-user Mac app is bound to one specific library. Keep other copies
# and explicit command-line invocations independent.
pcc_app="$HOME/Applications/Command Center.app"
if [[ $# == 0 && -d "$pcc_app" ]]; then
    pcc_root="$(/usr/libexec/PlistBuddy -c 'Print :LibraryRoot' "$pcc_app/Contents/Info.plist" 2>/dev/null || true)"
    if [[ "$pcc_root" == "$PWD" ]]; then
        exec /usr/bin/open "$pcc_app"
    fi
fi
pcc_python=""
for pcc_candidate in "$(command -v python3 || true)" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    [[ -n "$pcc_candidate" && -x "$pcc_candidate" ]] || continue
    if [[ "$pcc_candidate" == "/usr/bin/python3" ]] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
        continue
    fi
    if "$pcc_candidate" -B -c '
import sqlite3
import sys
if sys.version_info < (3, 9):
    sys.exit(1)
with sqlite3.connect(":memory:") as db:
    db.execute("CREATE VIRTUAL TABLE probe USING fts5(term)")
' >/dev/null 2>&1; then
        pcc_python="$pcc_candidate"
        break
    fi
done
if [[ -z "$pcc_python" ]]; then
    print -u2 -- "Project Command Center needs Python 3.9 or later with SQLite FTS5."
    print -u2 -- "See README.md for setup, then open Launch.command again."
    exit 1
fi
exec "$pcc_python" -B command_center.py --port 0 --open-browser "$@"
