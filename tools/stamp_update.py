"""Refresh the release inventory from a reviewed app tree before packaging."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / 'mac/library_files.py').is_file():
    ROOT = ROOT / 'mac'
sys.path.insert(0, str(ROOT))
import library_files

manifest = ROOT / 'update-manifest.json'
hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
          for name in library_files.FILES if name not in library_files.EMPTY and name != manifest.name}
expected = (json.dumps(hashes, indent=2, sort_keys=True) + '\n').encode()
if sys.argv[1:] == ['--check']:
    if manifest.read_bytes() != expected:
        raise SystemExit('The release inventory is stale.')
elif len(sys.argv) == 1:
    manifest.write_bytes(expected)
else:
    raise SystemExit('Usage: stamp_update.py [--check]')
