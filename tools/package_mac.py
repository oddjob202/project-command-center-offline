"""Build the downloadable Mac ZIP from an explicit, empty app manifest."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "mac"
TITLE = "Project Command Center for Mac"
FILES = (
    "Launch.command", "README.md", "SCAN-WITH-CODEX.md",
    "appearance.py", "appearance-themes.json", "catalog.json", "codex-snapshot.json",
    "codex_folders.py", "command_center.py", "desktop-folders.json", "image_library.py",
    "image_zip.py", "imports.py", "scan_library.py", "store.py",
    "scan/collect-chatgpt.js", "scan/receive.py", "static/app.js", "static/index.html",
    "static/theme.css", "static/appearance.css", "static/appearance.js",
    "static/moonlit-woodland.jpg", "static/redrock-dusk.jpg",
    "guide/start.jpg", "guide/scan.jpg", "guide/inbox.jpg",
)
EMPTY = {
    "catalog.json": {"collections": [["workspace", "Workspace"]], "projects": [], "featured": []},
    "desktop-folders.json": [],
    "codex-snapshot.json": {"as_of": None, "threads": []},
}


def build(destination):
    files = {}
    for name in FILES:
        source = APP / name
        if not source.is_file() or source.resolve() != source:
            raise ValueError(f"Expected a regular app file for {name}")
        data = source.read_bytes()
        if name in EMPTY and json.loads(data) != EMPTY[name]:
            raise ValueError(f"Expected an empty workspace in {name}")
        if any(path in data for path in (b"/Users/", b"/Volumes/", b"/private/var/")):
            raise ValueError(f"Local path in {name}")
        files[f"{TITLE}/{name}"] = data
    destination.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(destination, "x") as archive:
        for name, data in files.items():
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if name.endswith(".command") else 0o100644) << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=6)
    with ZipFile(destination) as archive:
        if archive.namelist() != list(files) or any(archive.read(k) != v for k, v in files.items()):
            raise ValueError("Archive verification failed")
    print(hashlib.sha256(destination.read_bytes()).hexdigest(), destination.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, default=ROOT / "dist/project-command-center-mac.zip")
    build(parser.parse_args().output)
