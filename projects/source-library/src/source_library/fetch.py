"""A polite, resumable HTTP GET client.

- one descriptive User-Agent, no personal details
- a minimum interval between requests to the same host
- robots.txt is read once per host and obeyed, also for the target of a redirect
- bodies are cached on disk, so an interrupted run resumes where it stopped
- GET only; nothing is ever sent except the request line and headers

The network is behind `transport`, so tests replace it and never open a socket.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

USER_AGENT = (
    "samsara-labs-source-library/0.1 "
    "(open research text collector; obeys robots.txt; rate-limited)"
)

Transport = Callable[[str, dict], tuple[int, dict, bytes]]


class FetchError(Exception):
    """The URL could not be fetched. `reason` is short and safe to report."""

    def __init__(self, url: str, reason: str):
        super().__init__(f"{reason}: {url}")
        self.url = url
        self.reason = reason


class RobotsDisallowed(FetchError):
    pass


@dataclass
class FetchResult:
    url: str
    body: bytes
    sha256: str
    retrieved_at: str  # UTC, ISO 8601, seconds
    from_cache: bool


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand a redirect back to the Fetcher instead of following it unseen, so
    that robots.txt and the rate limit also apply to where it points."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


REDIRECTS = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5
DEFAULT_MAX_BYTES = 20 * 1024 * 1024  # per file; a source may ask for more in the manifest


def urllib_transport(max_bytes: int, timeout: float = 60.0) -> Transport:
    """The real transport. Honours HTTPS_PROXY and the system CA settings.
    It does not follow redirects: it returns the 3xx status and its headers."""
    opener = urllib.request.build_opener(_NoRedirect)

    def transport(url: str, headers: dict) -> tuple[int, dict, bytes]:
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read(max_bytes + 1)
                return response.status, dict(response.headers), body
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers or {}), b""
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise FetchError(url, f"network error ({reason})") from error

    return transport


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Fetcher:
    def __init__(
        self,
        cache_dir: Path | None,
        *,
        transport: Transport | None = None,
        user_agent: str = USER_AGENT,
        min_interval: float = 1.0,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_retries: int = 3,
        respect_robots: bool = True,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], str] = utc_now,
    ):
        self.cache_dir = cache_dir
        self.transport = transport or urllib_transport(max_bytes)
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.max_bytes = max_bytes
        self.max_retries = max_retries
        self.respect_robots = respect_robots
        self._sleep = sleep
        self._clock = clock
        self._now = now
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.requests_made = 0

    # -- cache -------------------------------------------------------------

    def _cache_paths(self, url: str) -> tuple[Path, Path] | None:
        if self.cache_dir is None:
            return None
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.body", self.cache_dir / f"{key}.json"

    def _read_cache(self, url: str) -> FetchResult | None:
        paths = self._cache_paths(url)
        if not paths or not paths[0].exists() or not paths[1].exists():
            return None
        meta = json.loads(paths[1].read_text(encoding="utf-8"))
        body = paths[0].read_bytes()
        if meta.get("url") != url or hashlib.sha256(body).hexdigest() != meta.get("sha256"):
            return None  # damaged or half-written entry: fetch again
        return FetchResult(url, body, meta["sha256"], meta["retrieved_at"], True)

    def _write_cache(self, result: FetchResult) -> None:
        paths = self._cache_paths(result.url)
        if not paths:
            return
        paths[0].parent.mkdir(parents=True, exist_ok=True)
        paths[0].write_bytes(result.body)
        meta = {"url": result.url, "sha256": result.sha256, "retrieved_at": result.retrieved_at}
        paths[1].write_text(json.dumps(meta), encoding="utf-8")  # written last

    # -- politeness --------------------------------------------------------

    def _wait_for_host(self, host: str) -> None:
        last = self._last_request.get(host)
        if last is not None:
            wait = self.min_interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_request[host] = self._clock()

    def _request(self, url: str) -> tuple[int, dict, bytes]:
        host = urllib.parse.urlsplit(url).netloc
        self._wait_for_host(host)
        self.requests_made += 1
        return self.transport(url, {"User-Agent": self.user_agent, "Accept": "*/*"})

    def allowed_by_robots(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urllib.parse.urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = self._load_robots(origin)
        parser = self._robots[origin]
        if parser is None:  # robots.txt could not be read: stay out
            return False
        return parser.can_fetch(self.user_agent, url)

    def _load_robots(self, origin: str) -> urllib.robotparser.RobotFileParser | None:
        parser = urllib.robotparser.RobotFileParser()
        try:
            status, _headers, body = self._request(origin + "/robots.txt")
        except FetchError:
            return None
        if status in (401, 403):
            parser.parse(["User-agent: *", "Disallow: /"])
        elif 400 <= status < 500:
            parser.parse([])  # no robots.txt: nothing is disallowed
        elif status == 200:
            parser.parse(body.decode("utf-8", errors="replace").splitlines())
        else:
            return None
        return parser

    # -- fetch -------------------------------------------------------------

    def get(self, url: str, *, refresh: bool = False) -> FetchResult:
        if not url.startswith("https://"):
            raise FetchError(url, "only https URLs are fetched")
        url = urllib.parse.quote(url, safe=":/?&=%#+,;@")  # non-ASCII paths
        if not refresh:
            cached = self._read_cache(url)
            if cached:
                return cached
        if not self.allowed_by_robots(url):
            raise RobotsDisallowed(url, "disallowed by robots.txt")

        delay = 2.0
        target, hops, attempt = url, 0, 0
        while attempt < self.max_retries:
            attempt += 1
            status, headers, body = self._request(target)
            if status in REDIRECTS:
                location = {k.lower(): v for k, v in headers.items()}.get("location")
                if not location:
                    raise FetchError(url, f"HTTP {status} without a Location header")
                hops += 1
                if hops > MAX_REDIRECTS:
                    raise FetchError(url, f"more than {MAX_REDIRECTS} redirects")
                target = urllib.parse.urljoin(target, location)
                if not target.startswith("https://"):
                    raise FetchError(url, "redirects to a URL that is not https")
                if not self.allowed_by_robots(target):
                    raise RobotsDisallowed(url, "redirects to a page disallowed by robots.txt")
                attempt -= 1  # a redirect is not a failed attempt
                continue
            if status == 200:
                if len(body) > self.max_bytes:
                    raise FetchError(url, f"larger than {self.max_bytes} bytes")
                result = FetchResult(
                    url, body, hashlib.sha256(body).hexdigest(), self._now(), False
                )
                self._write_cache(result)
                return result
            if status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                retry_after = {k.lower(): v for k, v in headers.items()}.get("retry-after", "")
                wait = float(retry_after) if retry_after.isdigit() else delay
                self._sleep(min(wait, 120.0))
                delay *= 2
                continue
            raise FetchError(url, f"HTTP {status}")
        raise FetchError(url, "gave up")  # pragma: no cover
