"""Write a local scan stream to a private file, committing only complete JSON rows."""

import json
import os
from pathlib import Path
import stat
import sys


def main():
    path = Path(sys.argv[1]).absolute()
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise SystemExit("Scan results require an owner-only directory.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "ab", buffering=0) as output:
        info = os.fstat(output.fileno())
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
            raise SystemExit("Scan results require an owner-only file.")
        print("READY", flush=True)
        for line in sys.stdin.buffer:
            if line == b"END\n":
                os.fsync(output.fileno())
                print("COMPLETE", flush=True)
                return
            try:
                row = json.loads(line)
                if not isinstance(row.get("id"), str) or row.get("state") not in ("complete", "partial", "failed", "pending"):
                    raise ValueError("Invalid row")
            except (ValueError, TypeError, AttributeError):
                raise SystemExit("Invalid scan data.")
            output.write(line)
    raise SystemExit("The scan connection ended early.")


if __name__ == "__main__":
    main()
