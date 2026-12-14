"""Read local Git checkpoints without running Git or reading objects outside a snapshot.

The full-tree snapshot, including the worktree and .git, is the backup. A HEAD
and index digest identify its Git state without staging, refreshing the index,
executing hooks, resolving remote names or fetching missing objects.
"""
from contextlib import ExitStack
import hashlib
import os
import re
import stat


_UNSUPPORTED = "A Git repository needs separate review before it can be backed up."
_CHANGED = "Git metadata changed during verification. Try again after saving your work."
_GIT = re.compile(r"/\.git(?=/|$)", re.IGNORECASE)
_OID = re.compile(rb"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?")
_UNSAFE_CONFIG = re.compile(
    rb"^[ \t]*(?:\[[ \t]*include(?:if)?\b|(?:worktree|worktreeconfig|partialclone|promisor|refstorage)\b)",
    re.I | re.M)


def _require(ok, message=_UNSUPPORTED):
    if not ok:
        raise ValueError(message)


def _member(root, snapshot, key, *, digest_only=False, limit=4096):
    """Read only the selected regular file, pinned to the full snapshot."""
    detail = snapshot.details[key]
    _require(stat.S_ISREG(detail[0]))
    expected = detail[7] if detail[7] is not None else snapshot.details[detail[5]][7]
    _require(expected is not None)
    parts = key[1:].split("/")
    _require(all(part not in ("", ".", "..") for part in parts))
    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        directory = os.open(root, flags | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        info = os.fstat(directory)
        _require((info.st_dev, info.st_ino) == snapshot.stamps[""][:2], _CHANGED)
        for part in parts[:-1]:
            directory = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)
        fd = os.open(parts[-1], flags, dir_fd=directory)
        stream = stack.enter_context(os.fdopen(fd, "rb"))
        info = os.fstat(fd)
        stamp = (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                 info.st_mtime_ns, info.st_ctime_ns)
        _require(stamp == snapshot.stamps[key][:6], _CHANGED)
        if digest_only:
            return expected.hex()
        _require(info.st_size <= limit)
        value = stream.read(info.st_size + 1)
        _require(hashlib.sha256(value).digest() == expected, _CHANGED)
        return value


def _oid(raw):
    _require(_OID.fullmatch(raw) and int(raw, 16))
    return raw.decode("ascii").lower()


def _ref(raw):
    _require(raw.startswith(b"refs/") and b".." not in raw and b"@{" not in raw)
    _require(all(32 < c != 127 and c not in b"~^:?*[\\" for c in raw))
    _require(all(part and not part.startswith(b".") and not part.endswith((b".lock", b"."))
                 for part in raw.split(b"/")))
    return raw.decode("utf-8")


def _checkpoint(root, snapshot, git):
    entries = snapshot.details
    _require(all(stat.S_ISDIR(entries[git + "/" + folder][0]) for folder in ("objects", "refs")))
    if git + "/config" in entries:
        # Detect redirected worktrees, external includes and partial clones.
        # Never resolve config references or return config data.
        config = _member(root, snapshot, git + "/config", limit=4 * 1024 * 1024)
        _require(not _UNSAFE_CONFIG.search(config))
    return _head_state(root, snapshot, git, git, git)


def _head_state(root, snapshot, worktree, git, common):
    entries = snapshot.details
    index = git + "/index"
    result = dict(path=worktree[1:-5] or ".", head=None, ref=None,
                  index=_member(root, snapshot, index, digest_only=True) if index in entries else None)
    raw = _member(root, snapshot, git + "/HEAD").rstrip(b"\r\n")
    if not raw.startswith(b"ref: "):
        result["head"] = _oid(raw)
        return result
    ref = result["ref"] = _ref(raw[5:])
    loose = common + "/" + ref
    packed = common + "/packed-refs"
    if loose in entries:
        result["head"] = _oid(_member(root, snapshot, loose).rstrip(b"\r\n"))
    elif packed in entries:
        refs = _member(root, snapshot, packed, limit=64 * 1024 * 1024)
        for line in refs.splitlines():
            if line.startswith((b"#", b"^")):
                continue
            oid, separator, name = line.partition(b" ")
            _require(separator and name)
            if name == raw[5:]:
                _require(result["head"] is None)
                result["head"] = _oid(oid)
    # A symbolic branch without either a loose or packed ref is unborn.
    _require(result["head"] or ref.startswith("refs/heads/"))
    return result


def checkpoints(root, snapshot):
    """Return private manifest entries from storage_transfer._snapshot(root, full=True).

    The caller rechecks the full tree stamps before publishing the backup.
    Relative paths and branch names belong in the private manifest only.
    """
    try:
        _require("" in snapshot.details and len(snapshot.details) == len(snapshot.stamps))
        repos = []
        for key, detail in snapshot.details.items():
            match = _GIT.search(key)
            if not match:
                # Do not silently count a bare repository as a normal project.
                if key.endswith("/HEAD") and key[:-5] + "/objects" in snapshot.details:
                    _require(key[:-5] + "/refs" not in snapshot.details)
                continue
            _require(match.group() == "/.git" and not stat.S_ISLNK(detail[0]))
            internal = key[match.end():].lower()
            if not internal:
                # A .git file can refer to a linked worktree or external gitdir.
                _require(stat.S_ISDIR(detail[0]))
                repos.append(key)
            else:
                _require(internal.split("/", 2)[1] not in {
                    "commondir", "gitdir", "worktrees", "modules", "shallow", "reftable"})
                _require(internal not in ("/objects/info/alternates", "/objects/info/http-alternates"))
                _require(not internal.endswith((".lock", ".promisor")))
        return [_checkpoint(root, snapshot, git) for git in sorted(repos)]
    except (OSError, KeyError, UnicodeError, IndexError):
        raise ValueError(_UNSUPPORTED) from None


def grouped_checkpoints(root, snapshot, original, related):
    """Verify legacy shared layouts without opening any path named by Git.

    The caller vouches for the exact original object directories in related.
    Every linked worktree and its admin directory must be in this snapshot.
    Paths from metadata are compared as labels only, never resolved on disk.
    """
    entries = snapshot.details
    base = os.fsencode(original)

    def absolute(key):
        return base + os.fsencode(key)

    def pointer(key):
        raw = _member(root, snapshot, key).removesuffix(b"\n").removesuffix(b"\r")
        _require(raw and not any(c in raw for c in (b"\n", b"\r", b"\0")))
        return raw

    def points_to(raw, source, target):
        expected = absolute(target)
        return raw in (expected, os.path.relpath(expected, os.path.dirname(absolute(source))))

    def config(git, *, sparse=False):
        key = git + ("/config.worktree" if sparse else "/config")
        if key not in entries:
            return False
        data = _member(root, snapshot, key, limit=4 * 1024 * 1024)
        _require(b"\0" not in data)
        section, enabled = b"", False
        for raw in data.splitlines():
            line = raw.strip().lower()
            if not line or line.startswith((b"#", b";")):
                continue
            _require(not line.endswith(b"\\"))
            if line.startswith(b"["):
                _require(line.endswith(b"]") and b"]" not in line[1:-1]
                         and not _UNSAFE_CONFIG.search(line))
                section = line[1:-1].strip()
                if sparse:
                    _require(section in (b"core", b"index"))
                continue
            name, _, value = line.partition(b"=")
            name, value = name.strip(), value.strip()
            if sparse:
                _require((section, name) in {(b"core", b"sparsecheckout"), (b"core", b"sparsecheckoutcone"),
                                             (b"index", b"sparse")}
                         and value in (b"true", b"false", b"1", b"0", b"yes", b"no", b"on", b"off"))
            elif section == b"extensions" and name == b"worktreeconfig":
                _require(not enabled and value == b"true")
                enabled = True
            else:
                _require(not _UNSAFE_CONFIG.search(line))
        return enabled

    try:
        _require("" in entries and len(entries) == len(snapshot.stamps))
        _require(base.startswith(b"/") and not base.startswith(b"//") and os.path.normpath(base) == base)
        external = {os.fsencode(path) for path in related}
        _require(all(path.startswith(b"/") and not path.startswith(b"//") and path.endswith(b"/.git/objects")
                     and os.path.normpath(path) == path for path in external))
        repos, links, admins = set(), set(), {}
        for key, detail in entries.items():
            match = _GIT.search(key)
            if not match:
                if key.endswith("/HEAD") and key[:-5] + "/objects" in entries:
                    _require(key[:-5] + "/refs" not in entries)
                continue
            _require(match.group() == "/.git" and not stat.S_ISLNK(detail[0]))
            git, internal = key[:match.end()], key[match.end():]
            if not internal:
                _require(stat.S_ISDIR(detail[0]) or stat.S_ISREG(detail[0]))
                (repos if stat.S_ISDIR(detail[0]) else links).add(key)
                continue
            _require(not _GIT.search(internal) and not internal.lower().endswith((".lock", ".promisor")))
            parts = internal[1:].split("/")
            first = parts[0].lower()
            _require(first not in {"commondir", "gitdir", "modules", "reftable"})
            if first in {"worktrees", "shallow", "config", "config.worktree"}:
                _require(first == parts[0])
            if internal.lower() in ("/objects/info/alternates", "/objects/info/http-alternates"):
                _require(internal == "/objects/info/alternates")
            if first == "worktrees":
                if len(parts) <= 2:
                    _require(stat.S_ISDIR(detail[0]))
                    if len(parts) == 2:
                        admins[key] = git
                else:
                    _require(parts[2].lower() not in {"locked", "worktrees", "objects", "config",
                                                      "modules", "reftable", "shallow"})
                    if parts[2].lower() in {"config.worktree", "gitdir", "commondir"}:
                        _require(parts[2] == parts[2].lower())
        objects = {absolute(git + "/objects") for git in repos}
        enabled = set()
        for git in repos:
            _require(all(stat.S_ISDIR(entries[git + "/" + sub][0]) for sub in ("objects", "refs")))
            if config(git):
                enabled.add(git)
            if git + "/config.worktree" in entries:
                _require(git in enabled)
                config(git, sparse=True)
            shallow = git + "/shallow"
            if shallow in entries:
                lines = _member(root, snapshot, shallow, limit=16 * 1024 * 1024).splitlines()
                _require(lines and all(_oid(line) and len(line) == len(lines[0]) for line in lines))
            alternates = git + "/objects/info/alternates"
            if alternates in entries:
                paths = _member(root, snapshot, alternates, limit=1024 * 1024).splitlines()
                _require(paths and all(path != absolute(git + "/objects") and
                                       (path in objects or path in external) for path in paths))
        records = {git: _head_state(root, snapshot, git, git, git) for git in repos}
        _require(len(links) == len(admins))
        for link in links:
            raw = pointer(link)
            _require(raw.startswith(b"gitdir: "))
            choices = [admin for admin in admins if points_to(raw[8:], link, admin)]
            _require(len(choices) == 1)
            admin = choices[0]
            common = admins.pop(admin)
            _require(common in repos and points_to(pointer(admin + "/gitdir"), admin + "/gitdir", link)
                     and points_to(pointer(admin + "/commondir"), admin + "/commondir", common))
            if admin + "/config.worktree" in entries:
                _require(common in enabled)
                config(admin, sparse=True)
            records[link] = _head_state(root, snapshot, link, admin, common)
        return [records[key] for key in sorted(records)]
    except (OSError, KeyError, UnicodeError, IndexError, TypeError):
        raise ValueError(_UNSUPPORTED) from None
