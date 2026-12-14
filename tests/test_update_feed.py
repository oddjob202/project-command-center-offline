"""Offline tests using stub HTTPS and an ephemeral RSA key, never the release key."""

from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import update_feed as feed


def manifest(version="1.4.0", **changes):
    record = dict(tag_name="v" + version, draft=False, prerelease=False, assets=[
        dict(name=feed._ZIP, state="uploaded", size=500),
        dict(name=feed._SIG, state="uploaded", size=384),
    ])
    record.update(changes)
    return json.dumps(record).encode()


class Response(BytesIO):
    def __init__(self, body=b"", status=200, **headers):
        super().__init__(body)
        self.status = status
        self.getheader = headers.get


class Updates(unittest.TestCase):
    def setUp(self):
        # Exercise the same older/newer fixture boundary on every app version.
        installed = patch.object(feed, "VERSION", "1.3.0")
        installed.start()
        self.addCleanup(installed.stop)
        network = patch.object(feed, "HTTPSConnection")
        self.https = network.start()
        self.addCleanup(network.stop)
        self.http = self.https.return_value
        self.respond = self.http.getresponse

    def test_latest_uses_numeric_order_and_ignores_older_unsigned_releases(self):
        for version, expected in (("1.2.99", None), ("1.3.0", None), ("1.3.1", "1.3.1"),
                                  ("1.12.0", "1.12.0"), ("2.0.0", "2.0.0")):
            body = manifest(version) if expected else manifest(version, assets=[])
            self.respond.return_value = Response(body)
            self.assertEqual(feed.latest(), expected)
        self.https.assert_called_with("api.github.com", timeout=10)
        self.assertEqual(self.http.request.call_args.args,
                         ("GET", "/repos/oddjob202/project-command-center-offline/releases/latest"))

    def test_rejects_invalid_versions_before_network(self):
        for version in (None, [], 3, "1.2.99", "1.3.0", "v1.4.0", "2.0.0-alpha", "1.4",
                        "1.4.0+7", "1.04.0", "1.4.0\n", "2.0.0/../../other", "https://other"):
            with self.subTest(version=version), self.assertRaises(feed.Problem):
                feed.download(version)
        self.https.assert_not_called()

    def test_malformed_or_incomplete_release(self):
        pair = json.loads(manifest())["assets"]
        for body in (b"{invalid", b"[]", manifest(draft=True), manifest(prerelease=True),
                     manifest(tag_name="1.5.0"), manifest("01.5.0"), manifest("2.0.0-rc.1"),
                     manifest(assets=pair[:1]), manifest(assets=pair + pair),
                     manifest(assets=[dict(pair[0], state="new"), pair[1]]),
                     manifest(assets=[dict(pair[0], size=40 * 1024 * 1024), pair[1]]),
                     manifest(assets=[pair[0], dict(pair[1], size=True)])):
            with self.subTest(body=body), self.assertRaises(feed.Problem):
                self.respond.return_value = Response(body)
                feed.latest()

    def test_recheck_and_limits(self):
        self.respond.side_effect = [Response(manifest()), Response(manifest("1.5.0"))]
        self.assertEqual(feed.latest(), "1.4.0")
        with self.assertRaises(feed.Problem):
            feed.download("1.4.0")
        self.assertEqual(self.https.call_count, 2)
        for response in (Response(b"x" * 385), Response(b"x", **{"Content-Length": "1025"}),
                         Response(b"x", **{"Content-Length": "384"}), Response(status=429),
                         TimeoutError("private request")):
            self.respond.side_effect = [Response(manifest()), response]
            with self.assertRaises(feed.Problem) as caught:
                feed.download("1.4.0")
            self.assertNotIn("private", str(caught.exception))

    def test_redirect_limits_and_authority(self):
        safe = "https://release-assets.githubusercontent.com/file?temporary=value"
        for url in ("http://release-assets.githubusercontent.com/file", safe + "#fragment",
                    "https://release-assets.githubusercontent.com.other.test/file",
                    "https://user@objects.githubusercontent.com/file", "https://localhost/file",
                    "https://objects.githubusercontent.com:8443/file", "//objects.githubusercontent.com/file"):
            self.respond.side_effect = [Response(manifest()), Response(status=302, Location=url)]
            with self.subTest(url=url), self.assertRaises(feed.Problem):
                feed.download("1.4.0")
        self.respond.side_effect = [Response(manifest()), Response(status=302, Location=safe),
                                    Response(status=302, Location=safe)]
        with self.assertRaises(feed.Problem):
            feed.download("1.4.0")
        self.respond.return_value = Response(status=302, Location=safe)
        self.respond.side_effect = None
        with self.assertRaises(feed.Problem):
            feed.latest()

    def test_signature_and_replay(self):
        data = BytesIO()
        with ZipFile(data, "w") as package:
            package.writestr("Command Center for Mac/update_feed.py", 'VERSION = "1.4.0"\n')
        archive = data.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            private = Path(folder) / "test.pem"
            public = Path(folder) / "public.pem"

            def openssl(*args, data=b""):
                return subprocess.run(["/usr/bin/openssl", *args], check=True,
                                      input=data, capture_output=True, timeout=15).stdout

            openssl("genrsa", "-out", str(private), "3072")
            openssl("rsa", "-in", str(private), "-pubout", "-out", str(public))
            signature = openssl("dgst", "-sha256", "-sign", str(private), data=archive)
            marker = "https://release-assets.githubusercontent.com/file?temporary=value"

            def fetch(version="1.4.0", body=archive, sig=signature):
                assets = [dict(name=feed._ZIP, state="uploaded", size=len(body),
                               browser_download_url="https://untrusted.test/"),
                          dict(name=feed._SIG, state="uploaded", size=len(sig))]
                self.respond.side_effect = [Response(manifest(version, assets=assets)),
                                            Response(status=302, Location=marker), Response(sig),
                                            Response(status=302, Location=marker), Response(body)]
                return feed.download(version)

            with patch.object(feed, "_PUBLIC_KEY", public):
                self.assertEqual(fetch(), archive)
                self.assertEqual([c.args[0] for c in self.https.call_args_list], [
                    "api.github.com", "github.com", "release-assets.githubusercontent.com",
                    "github.com", "release-assets.githubusercontent.com"])
                prefix = "/oddjob202/project-command-center-offline/releases/download/v1.4.0/"
                calls = self.http.request.call_args_list
                self.assertEqual(calls[1].args[1], prefix + feed._SIG)
                self.assertEqual(calls[3].args[1], prefix + feed._ZIP)
                for call in calls:
                    self.assertEqual(set(call.kwargs["headers"]), {"User-Agent", "Accept-Encoding", "Accept"})
                with self.assertRaises(feed.Problem):
                    fetch(version="1.5.0")
                with self.assertRaises(feed.Problem):
                    fetch(sig=bytes(len(signature)))
                with self.assertRaises(feed.Problem):
                    fetch(sig=signature + b"x")
                with patch.object(feed, "ZipFile", side_effect=AssertionError("Opened unverified ZIP")):
                    with self.assertRaises(feed.Problem):
                        fetch(body=archive + b"tampering")
                public.unlink()
                with self.assertRaises(feed.Problem) as caught:
                    fetch()
                self.assertNotIn(folder, str(caught.exception))
