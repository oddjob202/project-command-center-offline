"""Read the public Mac release and authenticate its ZIP before installation."""

from http.client import HTTPSConnection, HTTPException
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Optional
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile


VERSION = "1.4.3"
_REPO = "oddjob202/project-command-center-offline"
_LATEST = f"/repos/{_REPO}/releases/latest"
_ZIP = "project-command-center-mac.zip"
_SIG = _ZIP + ".sig"
# LibreSSL may silently ignore bytes after a valid signature. The pinned
# RSA-3072 key produces exactly 384 bytes per detached binary signature.
_LIMITS = {_ZIP: 32 * 1024 * 1024, _SIG: 384}
_CDNS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
         "github-releases.githubusercontent.com"}
_PUBLIC_KEY = Path(__file__).resolve().with_name("update-key.pem")
_PART = r"(?:0|[1-9][0-9]{0,8})"
_STABLE = re.compile(rf"{_PART}\.{_PART}\.{_PART}")
_UNAVAILABLE = "Couldn’t reach the public release on GitHub. Try again later."
_INCOMPLETE = "The public release is incomplete or unsupported."
_UNVERIFIED = "Couldn’t verify the signed update. Nothing was installed."


class Problem(ValueError):
    """Errors safe to display without disclosing local paths or signed URLs."""


def _newer(version):
    if not isinstance(version, str) or not _STABLE.fullmatch(version):
        raise Problem(_INCOMPLETE)
    return tuple(map(int, version.split("."))) > tuple(map(int, VERSION.split(".")))


def _redirect(location):
    if (not location or len(location) > 8192 or not re.fullmatch(r"[!-~]+", location)
            or "#" in location or "\\" in location):
        raise Problem(_INCOMPLETE)
    target = urlsplit(location)
    # Exact authority also excludes userinfo, alternate ports and lookalike domains.
    if (target.scheme != "https" or target.netloc not in _CDNS
            or not target.path.startswith("/") or target.path.startswith("//")):
        raise Problem(_INCOMPLETE)
    return target.netloc, target.path + ("?" + target.query if target.query else "")


def _get(host, path, limit):
    # Direct HTTPS avoids ambient cookies, proxy credentials and automatic redirects.
    headers = {"User-Agent": "Command-Center-Mac/" + VERSION, "Accept-Encoding": "identity",
               "Accept": "application/vnd.github+json" if host == "api.github.com" else "application/octet-stream"}
    deadline = time.monotonic() + 45
    try:
        while True:
            conn = HTTPSConnection(host, timeout=10)
            try:
                conn.request("GET", path, headers=headers)
                response = conn.getresponse()
                if host == "github.com" and response.status in (301, 302, 303, 307, 308):
                    host, path = _redirect(response.getheader("Location"))
                    continue  # Only github.com can redirect, and never to itself.
                if response.status in (403, 429):
                    raise Problem("GitHub is limiting update requests. Try again later.")
                if response.status != 200:
                    raise Problem(_UNAVAILABLE)
                length = response.getheader("Content-Length")
                if length is not None and (not length.isdigit() or int(length) > limit):
                    raise Problem(_INCOMPLETE)
                body = bytearray()
                while time.monotonic() < deadline:
                    chunk = response.read1(min(65536, limit + 1 - len(body)))
                    if not chunk:
                        if length is not None and int(length) != len(body):
                            raise Problem(_INCOMPLETE)
                        return bytes(body)
                    body.extend(chunk)
                    if len(body) > limit:
                        raise Problem(_INCOMPLETE)
                raise Problem(_UNAVAILABLE)
            finally:
                conn.close()
    except Problem:
        raise
    except (HTTPException, OSError, ValueError, OverflowError):
        raise Problem(_UNAVAILABLE) from None


def _release():
    raw = _get("api.github.com", _LATEST, 1024 * 1024)
    try:
        release = json.loads(raw)
    except (ValueError, RecursionError):
        raise Problem(_INCOMPLETE) from None
    if (not isinstance(release, dict) or release.get("draft") is not False
            or release.get("prerelease") is not False):
        raise Problem(_INCOMPLETE)
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise Problem(_INCOMPLETE)
    version = tag[1:]
    if not _newer(version):
        return None, {}
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise Problem(_INCOMPLETE)
    sizes = {}
    for asset in assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            raise Problem(_INCOMPLETE)
        name = asset["name"]
        if name not in _LIMITS:
            continue
        size = asset.get("size")
        if (name in sizes or asset.get("state") != "uploaded"
                or type(size) is not int or not 0 < size <= _LIMITS[name]):
            raise Problem(_INCOMPLETE)
        sizes[name] = size
    if sizes.keys() != _LIMITS.keys() or sizes[_SIG] != _LIMITS[_SIG]:
        raise Problem(_INCOMPLETE)
    return version, sizes


def latest() -> Optional[str]:
    """Return the newer stable version without the tag prefix, or None."""
    return _release()[0]


def _verify(archive, signature, version):
    try:
        if _PUBLIC_KEY.is_symlink() or not _PUBLIC_KEY.is_file():
            raise Problem(_UNVERIFIED)
        with tempfile.TemporaryDirectory() as folder:
            sigfile = Path(folder) / "release.sig"
            sigfile.write_bytes(signature)
            subprocess.run(
                ["/usr/bin/openssl", "dgst", "-sha256", "-verify", str(_PUBLIC_KEY),
                 "-signature", str(sigfile)], input=archive, check=True, timeout=10,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={"OPENSSL_CONF": "/dev/null"})
        # The public tag is unsigned. Bind it to the signed code to reject
        # replay of an older archive, without importing or executing anything.
        with ZipFile(BytesIO(archive)) as package:
            info = package.getinfo("Command Center for Mac/update_feed.py")
            if info.file_size > 256 * 1024:
                raise Problem(_UNVERIFIED)
            declared = re.findall(rb'^VERSION = "([^"]+)"$', package.read(info), re.MULTILINE)
            if declared != [version.encode("ascii")]:
                raise Problem(_UNVERIFIED)
    except (OSError, subprocess.SubprocessError, BadZipFile, KeyError, RuntimeError, ValueError):
        raise Problem(_UNVERIFIED) from None


def download(version: str) -> bytes:
    """Fetch and verify only the offered release, rechecking it before download."""
    if not _newer(version):
        raise Problem("Select a newer version of Command Center.")
    live, sizes = _release()
    if version != live:
        raise Problem("The available update changed. Check for updates again.")
    # Construct asset paths from fixed names and a validated tag. Never use
    # download URLs supplied by a client or in the release metadata.
    base = f"/{_REPO}/releases/download/v{version}/"
    signature = _get("github.com", base + _SIG, sizes[_SIG])
    archive = _get("github.com", base + _ZIP, sizes[_ZIP])
    if len(archive) != sizes[_ZIP] or len(signature) != sizes[_SIG]:
        raise Problem(_INCOMPLETE)
    _verify(archive, signature, version)
    return archive
