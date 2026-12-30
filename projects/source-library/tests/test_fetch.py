import json
import tempfile
import unittest
from pathlib import Path

from source_library.fetch import USER_AGENT, FetchError, Fetcher, RobotsDisallowed

from . import FIXTURES  # noqa: F401  (imports the no-network guard)


class FakeWeb:
    """Stands in for the network. Records every request."""

    def __init__(self, pages, robots=None):
        self.pages = dict(pages)  # url -> bytes | int | list of those
        self.robots = robots  # None means 404
        self.requests = []

    def __call__(self, url, headers):
        self.requests.append((url, headers))
        if url.endswith("/robots.txt"):
            if self.robots is None:
                return 404, {}, b""
            if isinstance(self.robots, int):
                return self.robots, {}, b""
            return 200, {}, self.robots.encode()
        answer = self.pages.get(url, 404)
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, int):
            return answer, {}, b""
        if isinstance(answer, tuple):  # (status, headers), e.g. a redirect
            return answer[0], answer[1], b""
        return 200, {}, answer

    def page_requests(self):
        return [u for u, _ in self.requests if not u.endswith("/robots.txt")]


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


def make(web, cache=None, **kw):
    clock = Clock()
    stamps = iter(f"2026-01-01T00:00:{i:02d}Z" for i in range(60))
    fetcher = Fetcher(
        cache, transport=web, sleep=clock.sleep, clock=clock.now, now=lambda: next(stamps), **kw
    )
    return fetcher, clock


class FetchTests(unittest.TestCase):
    def test_user_agent_is_descriptive_and_impersonal(self):
        web = FakeWeb({"https://a.example/x": b"hello"})
        fetcher, _ = make(web)
        fetcher.get("https://a.example/x")
        for _url, headers in web.requests:
            self.assertEqual(headers["User-Agent"], USER_AGENT)
        self.assertIn("source-library", USER_AGENT)
        self.assertNotIn("@", USER_AGENT)
        # What goes to other people's servers says what the program is, not whose it is,
        # and the manifest overrides the default, so both are held to it.
        manifest = json.loads((Path(__file__).parents[1] / "manifest.json").read_text("utf-8"))
        for agent in (USER_AGENT, manifest["user_agent"]):
            self.assertNotIn("samsara", agent.lower())
        self.assertNotIn("Mozilla", USER_AGENT)

    def test_rate_limit_between_requests_to_one_host(self):
        web = FakeWeb({"https://a.example/1": b"1", "https://a.example/2": b"2", "https://b.example/1": b"3"})
        fetcher, clock = make(web, min_interval=2.0)
        fetcher.get("https://a.example/1")  # robots + page: one wait
        fetcher.get("https://a.example/2")
        self.assertEqual(clock.sleeps, [2.0, 2.0])
        fetcher.get("https://b.example/1")  # other host: only its own robots wait
        self.assertEqual(clock.sleeps, [2.0, 2.0, 2.0])

    def test_robots_disallow_blocks_the_request(self):
        web = FakeWeb({"https://a.example/private/x": b"secret", "https://a.example/open": b"ok"},
                      robots="User-agent: *\nDisallow: /private/\n")
        fetcher, _ = make(web)
        with self.assertRaises(RobotsDisallowed):
            fetcher.get("https://a.example/private/x")
        self.assertEqual(web.page_requests(), [])
        self.assertEqual(fetcher.get("https://a.example/open").body, b"ok")

    def test_robots_is_read_once_per_host(self):
        web = FakeWeb({"https://a.example/1": b"1", "https://a.example/2": b"2"}, robots="")
        fetcher, _ = make(web)
        fetcher.get("https://a.example/1")
        fetcher.get("https://a.example/2")
        self.assertEqual(sum(u.endswith("/robots.txt") for u, _ in web.requests), 1)

    def test_unreadable_robots_means_stay_out(self):
        for status in (500, 403):
            web = FakeWeb({"https://a.example/1": b"1"}, robots=status)
            fetcher, _ = make(web)
            with self.assertRaises(RobotsDisallowed):
                fetcher.get("https://a.example/1")
            self.assertEqual(web.page_requests(), [])

    def test_missing_robots_allows(self):
        web = FakeWeb({"https://a.example/1": b"1"}, robots=None)
        fetcher, _ = make(web)
        self.assertEqual(fetcher.get("https://a.example/1").body, b"1")

    def test_cache_makes_a_rerun_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = FakeWeb({"https://a.example/1": b"body"})
            first, _ = make(web, Path(tmp))
            one = first.get("https://a.example/1")
            self.assertFalse(one.from_cache)
            again_web = FakeWeb({})
            second, _ = make(again_web, Path(tmp))
            two = second.get("https://a.example/1")
            self.assertTrue(two.from_cache)
            self.assertEqual(again_web.requests, [])
            self.assertEqual((two.body, two.sha256, two.retrieved_at), (one.body, one.sha256, one.retrieved_at))

    def test_damaged_cache_entry_is_fetched_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = FakeWeb({"https://a.example/1": b"body"})
            fetcher, _ = make(web, Path(tmp))
            fetcher.get("https://a.example/1")
            next(Path(tmp).glob("*.body")).write_bytes(b"trunc")
            self.assertFalse(fetcher.get("https://a.example/1").from_cache)

    def test_retry_on_503_then_success(self):
        web = FakeWeb({"https://a.example/1": [503, 503, b"fine"]})
        fetcher, clock = make(web, min_interval=0)
        self.assertEqual(fetcher.get("https://a.example/1").body, b"fine")
        self.assertEqual(clock.sleeps, [2.0, 4.0])

    def test_404_fails_without_retry(self):
        web = FakeWeb({})
        fetcher, _ = make(web)
        with self.assertRaises(FetchError) as caught:
            fetcher.get("https://a.example/nope")
        self.assertEqual(caught.exception.reason, "HTTP 404")
        self.assertEqual(len(web.page_requests()), 1)

    def test_gives_up_after_max_retries(self):
        web = FakeWeb({"https://a.example/1": 503})
        fetcher, _ = make(web, min_interval=0)
        with self.assertRaises(FetchError):
            fetcher.get("https://a.example/1")
        self.assertEqual(len(web.page_requests()), 3)

    def test_plain_http_and_oversize_are_refused(self):
        web = FakeWeb({"https://a.example/big": b"x" * 11})
        fetcher, _ = make(web, max_bytes=10)
        with self.assertRaises(FetchError):
            fetcher.get("http://a.example/1")
        with self.assertRaises(FetchError):
            fetcher.get("https://a.example/big")
        self.assertNotIn("http://a.example/1", [u for u, _ in web.requests])

    def test_redirect_is_followed_only_where_robots_allows(self):
        web = FakeWeb(
            {
                "https://a.example/old": (301, {"Location": "/new"}),
                "https://a.example/new": b"moved here",
                "https://a.example/sneaky": (302, {"location": "https://a.example/private/x"}),
                "https://a.example/private/x": b"secret",
                "https://a.example/down": (302, {"Location": "http://a.example/plain"}),
                "https://a.example/loop": (302, {"Location": "/loop"}),
                "https://a.example/nowhere": (302, {}),
            },
            robots="User-agent: *\nDisallow: /private/\n",
        )
        fetcher, clock = make(web, min_interval=1.0)
        result = fetcher.get("https://a.example/old")
        self.assertEqual((result.url, result.body), ("https://a.example/old", b"moved here"))
        self.assertEqual(clock.sleeps, [1.0, 1.0])  # robots, /old, /new: the hop waits its turn too
        with self.assertRaises(RobotsDisallowed) as caught:
            fetcher.get("https://a.example/sneaky")
        self.assertEqual(caught.exception.reason, "redirects to a page disallowed by robots.txt")
        self.assertNotIn("https://a.example/private/x", web.page_requests())
        for path, reason in (
            ("down", "redirects to a URL that is not https"),
            ("loop", "more than 5 redirects"),
            ("nowhere", "HTTP 302 without a Location header"),
        ):
            with self.assertRaises(FetchError) as caught:
                fetcher.get(f"https://a.example/{path}")
            self.assertEqual(caught.exception.reason, reason)
        self.assertNotIn("http://a.example/plain", web.page_requests())

    def test_non_ascii_urls_are_percent_encoded(self):
        web = FakeWeb({"https://a.example/%E4%B9%9D": b"ok"})
        fetcher, _ = make(web)
        self.assertEqual(fetcher.get("https://a.example/九").body, b"ok")


if __name__ == "__main__":
    unittest.main()
