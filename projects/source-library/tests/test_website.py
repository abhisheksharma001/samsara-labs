"""The website path, end to end, against a web server the test starts itself.

Everything real is used: the collector, the Fetcher with its robots.txt and
rate-limit rules, the html_page adapter, and urllib over a real socket. The
only stand-in is the address: the manifest names https://library.test, and the
transport sends those requests to the test's own server on 127.0.0.1. Sockets
are allowed to 127.0.0.1 only, and only while a test in this file runs.
"""

import contextlib
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from source_library.collect import collect, load_manifest, offline_transport
from source_library.fetch import Fetcher, urllib_transport

from . import LOOPBACK, loopback_only

SITE = "https://library.test"
AGENT = "samsara-labs-source-library-test/0 (local end-to-end test; obeys robots.txt)"
CONTAINER = {"tag": "div", "attr": "id", "value": "text"}


def page(*paragraphs: str) -> bytes:
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    return (
        "<html><head><title>Handbook</title><script>var x = '<p>not text</p>';</script></head><body>"
        "<nav><p>Menu, not text</p></nav>"
        f'<div id="text">{body}</div>'
        "<p>Footer outside the container</p></body></html>"
    ).encode()


PAGES = {
    "/robots.txt": (200, {}, b"User-agent: *\nDisallow: /private/\n"),
    "/texts/one.html": (200, {}, page("Water is led through channels.", "Clay pipes are better than lead.")),
    "/texts/two.html": (200, {}, page("Lime is mixed with sand.")),
    "/texts/moved.html": (301, {"Location": "/texts/three.html"}, b""),
    "/texts/three.html": (200, {}, page("The page that moved.")),
    "/texts/trap.html": (302, {"Location": "/private/draft.html"}, b""),
    "/private/draft.html": (200, {}, page("SECRET draft that robots.txt keeps out.")),
}


def manifest_file(folder: Path) -> Path:
    def file(path: str, prefix: str) -> dict:
        return {"path": path, "language": "eng", "kind": "original", "container": CONTAINER, "ref_prefix": prefix}

    manifest = {
        "version": 1,
        "user_agent": AGENT,
        "sources": [
            {
                "id": "site",
                "name": "Local test site",
                "adapter": "html_page",
                "enabled": True,
                "tradition": "Test",
                "license": "CC0 1.0",
                "license_evidence": "written for this test",
                "attribution": "Test fixture",
                "repo_url": SITE,
                "base_url": SITE + "/",
                "works": [
                    {
                        "work_id": "handbook",
                        "work": "Handbook",
                        "author": None,
                        "topics": ["hydraulics"],
                        "files": [
                            file("texts/one.html", "1."),
                            file("private/draft.html", "9."),
                            file("texts/two.html", "2."),
                            file("texts/moved.html", "3."),
                            file("texts/trap.html", "4."),
                        ],
                    }
                ],
            }
        ],
    }
    path = folder / "manifest.json"
    path.write_text(json.dumps(manifest), "utf-8")
    return path


class WebsiteTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(loopback_only())
        # A proxy configured in the environment must not see requests to the test's own server.
        stack.enter_context(mock.patch.dict(os.environ, {"no_proxy": LOOPBACK, "NO_PROXY": LOOPBACK}))
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.requests: list[tuple[float, str, str, str]] = []  # arrival time, method, path, User-Agent
        log = self.requests

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                log.append((time.monotonic(), self.command, self.path, self.headers.get("User-Agent", "")))
                status, headers, body = PAGES.get(self.path, (404, {}, b""))
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = answer

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer((LOOPBACK, 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.local = f"http://{LOOPBACK}:{self.server.server_address[1]}"
        self.manifest = load_manifest(manifest_file(self.tmp))

    def transport(self, stop_before: str | None = None):
        real = urllib_transport(max_bytes=1024 * 1024, timeout=10)

        def transport(url: str, headers: dict):
            assert url.startswith(SITE + "/"), url
            if stop_before and url.endswith(stop_before):
                raise KeyboardInterrupt  # the person running the collector pressed Ctrl-C
            return real(self.local + url[len(SITE):], headers)

        return transport

    def run_collector(self, data: Path, *, interval: float = 0.0, stamp: str = "2026-01-01T00:00:00Z", **kw):
        fetcher = Fetcher(
            self.tmp / "cache", transport=self.transport(**kw), user_agent=AGENT, min_interval=interval, now=lambda: stamp
        )
        return collect(self.manifest, data, fetcher)

    def records(self, data: Path) -> list[dict]:
        path = data / "passages" / "site" / "handbook.eng.jsonl"
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()]

    def paths(self) -> list[str]:
        return [path for _when, _method, path, _agent in self.requests]

    def test_allowed_pages_are_collected_and_the_disallowed_one_is_never_requested(self):
        interval = 0.1
        report = self.run_collector(self.tmp / "data", interval=interval)

        records = self.records(self.tmp / "data")
        self.assertEqual(
            [(r["ref"], r["text"]) for r in records],
            [
                ("1.1", "Water is led through channels."),
                ("1.2", "Clay pipes are better than lead."),
                ("2.1", "Lime is mixed with sand."),
                ("3.1", "The page that moved."),
            ],
        )
        first = records[0]
        self.assertEqual(first["source_url"], SITE + "/texts/one.html")
        self.assertEqual((first["license"], first["retrieved_at"]), ("CC0 1.0", "2026-01-01T00:00:00Z"))
        self.assertEqual(records[3]["source_url"], SITE + "/texts/moved.html")  # the URL the manifest names

        # robots.txt first and once; then only allowed pages, in manifest order.
        self.assertEqual(
            self.paths(),
            ["/robots.txt", "/texts/one.html", "/texts/two.html", "/texts/moved.html", "/texts/three.html", "/texts/trap.html"],
        )
        self.assertNotIn("/private/draft.html", self.paths())
        for file in (self.tmp / "data").rglob("*"):
            if file.is_file():
                self.assertNotIn(b"SECRET", file.read_bytes(), file)
        self.assertEqual({method for _w, method, _p, _a in self.requests}, {"GET"})
        self.assertEqual({agent for _w, _m, _p, agent in self.requests}, {AGENT})

        files = {f["url"].removeprefix(SITE): f for f in report["sources"][0]["files"]}
        self.assertEqual((files["/texts/one.html"]["status"], files["/texts/one.html"]["records"]), ("ok", 2))
        self.assertEqual(
            (files["/private/draft.html"]["status"], files["/private/draft.html"]["reason"]),
            ("failed", "disallowed by robots.txt"),
        )
        self.assertEqual(files["/texts/trap.html"]["reason"], "redirects to a page disallowed by robots.txt")
        self.assertEqual(report["total_records"], 4)

        # The rate limit, measured where the requests arrive: never two within the interval.
        arrivals = [when for when, _m, _p, _a in self.requests]
        gaps = [later - earlier for earlier, later in zip(arrivals, arrivals[1:])]
        self.assertEqual(len(gaps), 5)
        self.assertGreaterEqual(min(gaps), interval * 0.8, gaps)
        self.assertGreaterEqual(arrivals[-1] - arrivals[0], interval * 5 * 0.95)

    def test_a_stopped_run_resumes_without_asking_again_for_what_it_has(self):
        data = self.tmp / "data"
        with self.assertRaises(KeyboardInterrupt):
            self.run_collector(data, stamp="2026-01-01T00:00:00Z", stop_before="/texts/two.html")
        self.assertEqual(self.paths(), ["/robots.txt", "/texts/one.html"])
        self.assertFalse((data / "passages").exists())  # stopped before anything was written
        self.assertEqual(len(list((self.tmp / "cache").glob("*.body"))), 1)  # but the fetched page is kept

        self.requests.clear()
        self.run_collector(data, stamp="2026-02-02T00:00:00Z")
        self.assertNotIn("/texts/one.html", self.paths())  # not fetched a second time
        self.assertEqual(
            self.paths(), ["/robots.txt", "/texts/two.html", "/texts/moved.html", "/texts/three.html", "/texts/trap.html"]
        )
        records = self.records(data)
        self.assertEqual([r["ref"] for r in records], ["1.1", "1.2", "2.1", "3.1"])
        self.assertEqual(
            [r["retrieved_at"] for r in records],
            ["2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", "2026-02-02T00:00:00Z", "2026-02-02T00:00:00Z"],
        )

        # A later run from the cache alone makes no request and writes the same passages.
        self.requests.clear()
        before = (data / "passages" / "site" / "handbook.eng.jsonl").read_bytes()
        offline = Fetcher(self.tmp / "cache", transport=offline_transport, respect_robots=False, min_interval=0)
        collect(self.manifest, data, offline)
        self.assertEqual(self.requests, [])
        self.assertEqual((data / "passages" / "site" / "handbook.eng.jsonl").read_bytes(), before)

    def test_only_the_loopback_address_is_reachable(self):
        import socket

        with self.assertRaisesRegex(AssertionError, "may only connect to 127.0.0.1"):
            socket.create_connection(("192.0.2.1", 80), timeout=1)
        with socket.socket() as sock, self.assertRaisesRegex(AssertionError, "may only connect to 127.0.0.1"):
            sock.connect(("192.0.2.1", 80))


class GuardIsBackTests(unittest.TestCase):
    def test_sockets_are_forbidden_again_outside_the_website_tests(self):
        import socket

        with self.assertRaisesRegex(AssertionError, "must not open network connections"):
            socket.create_connection((LOOPBACK, 9), timeout=1)
        with loopback_only():
            pass
        with self.assertRaisesRegex(AssertionError, "must not open network connections"):
            socket.create_connection((LOOPBACK, 9), timeout=1)


if __name__ == "__main__":
    unittest.main()
