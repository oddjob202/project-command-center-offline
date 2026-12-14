"""Read-only Darwin metadata verification for local APFS copies.

The caller checks the data fork, stat fields, parent directories and stability
of the tree during a scan. This module inspects the final object itself, even
when it is a dangling symlink. It never resolves the symlink's target.
"""
import ctypes as c
import errno
from hashlib import sha256
import os
import re
import sys


_FLAGS = 0x0001 | 0x0020  # XATTR_NOFOLLOW | XATTR_SHOWCOMPRESSION
_EXTENDED = 0x0100  # ACL_TYPE_EXTENDED
_FORK = b"com.apple.ResourceFork"
_CHUNK = 1024 * 1024


if sys.platform == "darwin":
    _libc = c.CDLL(None, use_errno=True)

    def _bind(name, result, *args):
        function = getattr(_libc, name)
        function.restype = result
        function.argtypes = args
        return function

    _list = _bind("listxattr", c.c_ssize_t, c.c_char_p, c.c_void_p, c.c_size_t, c.c_int)
    _get = _bind("getxattr", c.c_ssize_t, c.c_char_p, c.c_char_p, c.c_void_p,
                 c.c_size_t, c.c_uint32, c.c_int)
    _acl_get = _bind("acl_get_link_np", c.c_void_p, c.c_char_p, c.c_int)
    _acl_size = _bind("acl_size", c.c_ssize_t, c.c_void_p)
    _acl_copy = _bind("acl_copy_ext", c.c_ssize_t, c.c_void_p, c.c_void_p, c.c_ssize_t)
    _acl_free = _bind("acl_free", c.c_int, c.c_void_p)


def _check(result):
    if result < 0:
        code = c.get_errno() or errno.EIO
        raise OSError(code, os.strerror(code))
    return result


def _exact(result, expected):
    if _check(result) != expected:
        raise OSError(errno.EIO, "Metadata changed during verification.")


def _acl(raw):
    # Darwin uses ENOENT for both a missing ACL and a missing object. The
    # subsequent mandatory listxattr call distinguishes a missing object.
    acl = _acl_get(raw, _EXTENDED)
    if not acl:
        if c.get_errno() == errno.ENOENT:
            return b""
        _check(-1)
    try:
        size = _check(_acl_size(acl))
        data = c.create_string_buffer(size)
        _exact(_acl_copy(data, acl, size), size)
        return data.raw
    finally:
        _check(_acl_free(acl))


def _names(raw):
    size = _check(_list(raw, None, 0, _FLAGS))
    if not size:
        return ()
    names = c.create_string_buffer(size)
    _exact(_list(raw, names, size, _FLAGS), size)
    if names[-1] != b"\x00":
        raise OSError(errno.EIO, "Incomplete extended attribute list.")
    return sorted(names.raw[:-1].split(b"\x00"))


def _attribute(raw, name, digest, *, transfer=False):
    size = _check(_get(raw, name, None, 0, 0, _FLAGS))
    digest.update(len(name).to_bytes(8, "big"))
    digest.update(name)
    digest.update(size.to_bytes(8, "big"))
    if not size:
        return
    # Darwin only supports positional reads for the resource fork. Never
    # wrap a 32-bit offset or allocate an unbounded non-fork buffer.
    if name == _FORK:
        limit = _CHUNK
        if size > 1 << 32:
            raise OSError(errno.EFBIG, "Resource fork exceeds Darwin position range.")
    else:
        limit = 64 * _CHUNK
        if size > limit:
            raise OSError(errno.EFBIG, "Extended attribute exceeds verification limit.")
    data = c.create_string_buffer(min(size, limit))
    for position in range(0, size, limit):
        count = min(size - position, limit)
        _exact(_get(raw, name, data, count, position, _FLAGS), count)
        value = memoryview(data)[:count]
        if transfer and name == b"com.apple.quarantine":
            # ditto can stamp the new copy with its own transfer time. Compare
            # all flags, origin and event fields exactly. Leave both tags intact.
            value = _transfer_quarantine(bytes(value))
        digest.update(value)
    if name == _FORK:
        _exact(_get(raw, name, None, 0, 0, _FLAGS), size)


def _transfer_quarantine(value):
    fields = value.split(b";")
    if len(fields) == 4 and re.fullmatch(rb"[0-9a-fA-F]{8}", fields[1]):
        fields[1] = b"TIMESTAMP"
    return b";".join(fields)


def copy_tag_difference(original, copy):
    """Only for retention of BOTH files. No tag is ever written or removed."""
    def values(item):
        raw = os.fsencode(item)
        result = {}
        for key in _names(raw):
            h = sha256()
            _attribute(raw, key, h)
            result[key] = h.digest()
        return _acl(raw), result
    acl, first = values(original)
    other, second = values(copy)
    allowed = {b"com.apple.provenance", b"com.apple.quarantine"}
    return (acl == other and first.keys() <= second.keys() and
            all(first.get(key) == second.get(key) or key in allowed
                for key in first.keys() | second.keys()))


def fingerprint(path, *, split_provenance=False):
    """Hash the ACL and every xattr. Track OS copy provenance separately on request."""
    if sys.platform != "darwin":
        raise OSError(errno.ENOTSUP, "Metadata verification requires macOS.")
    raw = os.fsencode(path)
    if not raw or b"\x00" in raw:
        raise OSError(errno.EINVAL, "Invalid metadata path.")
    raw = raw.rstrip(b"/") or b"/"
    acl = _acl(raw)
    digest = sha256(len(acl).to_bytes(8, "big") + acl)
    provenance = None
    for name in _names(raw):
        if split_provenance and name == b"com.apple.provenance":
            provenance = sha256()
            _attribute(raw, name, provenance)
        else:
            _attribute(raw, name, digest, transfer=split_provenance)
    if split_provenance:
        return digest.digest(), provenance.digest() if provenance else None
    return digest.hexdigest()
