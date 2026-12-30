"""Scrapling as the website fetcher, held to the crawl rules of `sources/http.py`.

Not used by `wobot-ingest` yet, and Scrapling is only a dev dependency: this is the fetcher
under test. It has `PageFetcher`'s `fetch`, so a website source can take either.

Scrapling's own defaults are looser than the rules here: it presents itself as Chrome,
ignores robots.txt, follows redirects, retries without waiting and has no size limit. So
only its plain HTTP session is used, every option is set, and the rules around a request
are this module's. None of its spiders are used: they discover links to follow.
"""

import asyncio
import time
from collections import defaultdict
from collections.abc import Iterable
from types import TracebackType
from urllib.parse import urljoin, urlsplit

from curl_cffi import CurlError
from curl_cffi.curl import CURL_WRITEFUNC_ERROR
from protego import Protego
from scrapling.engines.toolbelt.custom import Response
from scrapling.fetchers import FetcherSession

from wobot.knowledge.sources.http import (
    MAX_BYTES,
    MAX_REDIRECTS,
    MIN_INTERVAL_SECONDS,
    TIMEOUT_SECONDS,
    USER_AGENT,
    FetchedPage,
    FetchError,
)

ROBOTS_AGENT = "wobot-ingest"  # the name a site's robots.txt would address us by
_REDIRECTS = (301, 302, 303, 307, 308)


class ScraplingFetcher:
    def __init__(
        self,
        allowed_hosts: set[str],
        *,
        min_interval: float = MIN_INTERVAL_SECONDS,
        max_bytes: int = MAX_BYTES,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self._allowed_hosts = allowed_hosts
        self._min_interval = min_interval
        self._max_bytes = max_bytes
        self._session_manager = FetcherSession(
            impersonate=None,  # no browser's TLS fingerprint
            stealthy_headers=False,  # no browser's headers
            headers={"User-Agent": USER_AGENT},
            follow_redirects=False,
            retries=1,  # one try: Scrapling's retries would not wait their turn
            timeout=timeout,
        )
        self._robots: dict[str, Protego] = {}
        self._last_request: dict[str, float] = {}
        # Held for a whole request, so a host never sees two connections at once.
        self._host_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def __aenter__(self) -> "ScraplingFetcher":
        self._session = await self._session_manager.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._session_manager.__aexit__(exc_type, exc, traceback)

    async def fetch(self, url: str, *, max_bytes: int | None = None) -> FetchedPage:
        """`max_bytes` replaces the fetcher's limit for this file, such as an image's."""
        for _ in range(MAX_REDIRECTS + 1):
            # Every hop is checked: a redirect must not lead outside the allowed hosts.
            self._check_host(url)
            if not (await self._robots_for(url)).can_fetch(url, ROBOTS_AGENT):
                raise FetchError(f"robots.txt disallows {url}")
            response, content = await self._get(url, max_bytes or self._max_bytes)
            if response.status in _REDIRECTS and (location := _header(response, "location")):
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise FetchError(f"{url} answered {response.status}")
            return FetchedPage(
                url=url,
                status=response.status,
                content=content,
                content_type=_header(response, "content-type"),
            )
        raise FetchError(f"more than {MAX_REDIRECTS} redirects from {url}")

    async def fetch_all(self, urls: Iterable[str]) -> dict[str, FetchedPage]:
        """Exactly these pages, or `FetchError`: a crawl that missed one yields nothing."""
        return {url: await self.fetch(url) for url in urls}

    def _check_host(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.hostname not in self._allowed_hosts:
            raise FetchError(f"{parts.hostname} is not an allowed host")

    async def _robots_for(self, url: str) -> Protego:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            response, content = await self._get(f"{origin}/robots.txt", self._max_bytes)
            if response.status >= 500:
                raise FetchError(f"{origin}/robots.txt answered {response.status}")
            # RFC 9309: rules that cannot be read (any 4xx) mean none apply.
            text = content.decode(errors="replace") if response.status == 200 else ""
            self._robots[origin] = Protego.parse(text.removeprefix("\ufeff"))
        return self._robots[origin]

    async def _get(self, url: str, max_bytes: int) -> tuple[Response, bytes]:
        """The response and its body, which is read here: Scrapling has no size limit, so
        the download is stopped as soon as the unpacked page passes ours."""
        body = bytearray()

        def receive(chunk: bytes) -> int:
            body.extend(chunk)
            return CURL_WRITEFUNC_ERROR if len(body) > max_bytes else len(chunk)

        host = urlsplit(url).netloc
        async with self._host_locks[host]:
            wait = self._last_request.get(host, 0) + self._min_interval - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request[host] = time.monotonic()
            try:
                response = await self._session.get(url, content_callback=receive)
            except CurlError as error:
                if len(body) > max_bytes:
                    raise FetchError(f"{url} is over {max_bytes} bytes") from error
                raise FetchError(f"{url} was not read: {error}") from error
        return response, bytes(body)


def _header(response: Response, name: str) -> str:
    return next((v for k, v in response.headers.items() if k.lower() == name), "") or ""
