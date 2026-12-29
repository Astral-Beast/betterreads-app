"""Tests for resuming downloads, using a small web server on this machine."""

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from betterreads import download

BODY = bytes(range(256)) * 40


class Handler(BaseHTTPRequestHandler):
    refuse = 0  # how many first lookups to drop without an answer
    cut_short = 0  # how many responses to break off half way

    def do_GET(self):
        if "latest" in self.path:
            if Handler.refuse:
                Handler.refuse -= 1
                self.close_connection = True
                return
            self.send_response(302)
            self.send_header("Location", "/ol_dump_works_2026-11-30.txt.gz")
            self.end_headers()
            return
        ranged = self.headers.get("Range")
        start = int(ranged[6:-1]) if ranged else 0
        body = BODY[start:]
        self.send_response(206 if ranged else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if ranged and Handler.cut_short:
            Handler.cut_short -= 1
            body = body[: len(body) // 2]
        try:
            self.wfile.write(body)
        except ConnectionError:
            pass

    def log_message(self, *args):
        pass


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        url = f"http://127.0.0.1:{self.server.server_port}/ol_dump_{{}}_latest.txt.gz"
        for patch in (
            mock.patch.object(download, "URL", url),
            mock.patch.object(download.time, "sleep"),
            mock.patch("builtins.print"),
            mock.patch.dict("os.environ", {"no_proxy": "127.0.0.1"}),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_resumes_a_partial_download_that_keeps_breaking(self):
        (self.folder / "works.2026-11-30.partial").write_bytes(BODY[:1000])
        (self.folder / "works.2026-10-31.partial").write_bytes(b"last month")
        Handler.cut_short = 3
        Handler.refuse = 2
        download.fetch("works", self.folder)
        self.assertEqual((self.folder / "works.gz").read_bytes(), BODY)
        self.assertEqual(list(self.folder.glob("*.partial")), [])

    def test_keeps_a_file_that_is_already_current(self):
        download.fetch("works", self.folder)
        with mock.patch.object(Path, "replace") as replace:
            download.fetch("works", self.folder)
        replace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
