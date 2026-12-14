"""Build the same verified blank Mac ZIP as Command Center's Share button."""

import argparse
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "mac"


def build(destination):
    # Reject redirected packaging code before importing from the checkout.
    for name in ("library_files.py", "share_package.py", "appearance.py", "appearance-themes.json"):
        source = APP / name
        if not source.is_file() or source.resolve() != source:
            raise ValueError(f"Expected a regular app file for {name}")

    sys.path.insert(0, str(APP))
    try:
        import library_files
        import share_package
    finally:
        sys.path.pop(0)

    # The shared manifest checks for an empty workspace, local paths, and links.
    files = library_files.blank_files(APP)
    if not files["SETUP-PROMPT.txt"].decode("utf-8").strip():
        raise ValueError("The setup prompt is missing.")
    data = share_package._archive(files)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as output:
        output.write(data)
    if destination.read_bytes() != data:
        raise ValueError("Archive verification failed")
    print(hashlib.sha256(data).hexdigest(), destination.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, default=ROOT / "dist/project-command-center-mac.zip")
    build(parser.parse_args().output)
