"""The nine crawl rules, each checked on Scrapling against a real local HTTP server."""

import asyncio
import gzip
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wobot.knowledge.sources.http import (
    MAX_BYTES,
    MIN_INTERVAL_SECONDS,
    TIMEOUT_SECONDS,
    USER_AGENT,
    FetchError,
)
from wobot.knowledge.sources.scrapling_fetcher import ScraplingFetcher

HOST = "127.0.0.1"
PAGE = (200, {}, b"<html><body>page</body></html>")


@dataclass
class Site:
    port: int = 0
    # Path → (status, headers, body), or a function that writes the response itself.
    routes: dict = field(default_factory=dict)
    requests: list = field(default_factory=list)  # (path, headers, arrival time)
    open_now: int = 0
    most_open: int = 0

    def url(self, path: str, host: str = HOST) -> str:
        return f"http://{host}:{self.port}{path}"

    @property
    def paths(self) -> list[str]:
        return [path for path, _, _ in self.requests]


@pytest.fixture
def site():
    state = Site(routes={"/robots.txt": (200, {}, b"User-agent: *\nDisallow: /private\n")})
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            with lock:
                state.requests.append((self.path, dict(self.headers), time.monotonic()))
                state.open_now += 1
                state.most_open = max(state.most_open, state.open_now)
            try:
                route = state.routes.get(self.path, (404, {}, b""))
                if callable(route):
                    route(self)
                    return
                status, headers, body = route
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the client stopped reading, as some tests want
            finally:
                with lock:
                    state.open_now -= 1

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((HOST, 0), Handler)
    state.port = server.server_port
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield state
    server.shutdown()
    server.server_close()


def fetcher(**options) -> ScraplingFetcher:
    return ScraplingFetcher({HOST}, **{"min_interval": 0} | options)


# 1. robots.txt is obeyed, the rules that name us included.


async def test_a_page_robots_txt_forbids_is_never_requested(site):
    site.routes["/private/x"] = PAGE
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match="robots.txt disallows"):
            await crawler.fetch(site.url("/private/x"))
    assert site.paths == ["/robots.txt"]


async def test_robots_rules_that_name_us_win_over_the_general_ones(site):
    site.routes["/robots.txt"] = (
        200,
        {},
        b"User-agent: *\nAllow: /\n\nUser-agent: wobot-ingest\nDisallow: /talks\n",
    )
    site.routes |= {"/talks": PAGE, "/papers": PAGE}
    async with fetcher() as crawler:
        await crawler.fetch(site.url("/papers"))
        with pytest.raises(FetchError, match="robots.txt disallows"):
            await crawler.fetch(site.url("/talks"))
    assert site.paths == ["/robots.txt", "/papers"]


async def test_robots_wildcards_as_the_wix_sites_write_them(site):
    site.routes["/robots.txt"] = (200, {}, b"User-agent: *\nAllow: /\nDisallow: *?lightbox=\n")
    site.routes["/speeches"] = PAGE
    async with fetcher() as crawler:
        await crawler.fetch(site.url("/speeches"))
        with pytest.raises(FetchError, match="robots.txt disallows"):
            await crawler.fetch(site.url("/speeches?lightbox=1"))


# 2. A robots.txt that cannot be read stops the run.


async def test_a_robots_txt_that_fails_on_the_server_stops_the_fetch(site):
    site.routes |= {"/robots.txt": (503, {}, b""), "/page": PAGE}
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match="robots.txt answered 503"):
            await crawler.fetch(site.url("/page"))
    assert site.paths == ["/robots.txt"]


async def test_a_robots_txt_that_never_answers_stops_the_fetch(site):
    site.routes |= {"/robots.txt": lambda handler: time.sleep(1), "/page": PAGE}
    async with fetcher(timeout=0.2) as crawler:
        with pytest.raises(FetchError, match="robots.txt was not read"):
            await crawler.fetch(site.url("/page"))
    assert "/page" not in site.paths


async def test_a_missing_robots_txt_sets_no_rules(site):
    del site.routes["/robots.txt"]
    site.routes["/page"] = PAGE
    async with fetcher() as crawler:
        assert (await crawler.fetch(site.url("/page"))).content == PAGE[2]


# 3. One request a second per host, one connection at a time.


async def test_requests_wait_a_second_even_when_asked_for_at_once(site):
    site.routes |= {"/a": PAGE, "/b": (302, {"Location": "/c"}, b""), "/c": PAGE}
    async with ScraplingFetcher({HOST}) as crawler:  # the default interval
        await asyncio.gather(crawler.fetch(site.url("/a")), crawler.fetch(site.url("/b")))
    arrivals = [at for _, _, at in site.requests]
    # robots.txt and the redirect count like any other request.
    assert sorted(set(site.paths)) == ["/a", "/b", "/c", "/robots.txt"]
    gaps = [later - earlier for earlier, later in zip(arrivals, arrivals[1:], strict=False)]
    assert MIN_INTERVAL_SECONDS == 1
    assert min(gaps) > 0.95  # a little slack for the time a request takes to arrive


async def test_a_slow_page_is_finished_before_the_next_request(site):
    def slow(handler):
        time.sleep(0.2)
        handler.send_response(200)
        handler.end_headers()

    site.routes |= {"/a": slow, "/b": slow, "/c": slow}
    async with fetcher() as crawler:
        await asyncio.gather(*(crawler.fetch(site.url(path)) for path in ("/a", "/b", "/c")))
    assert site.most_open == 1


# 4. Allowed hosts only, by exact name.


@pytest.mark.parametrize("host", ["localhost", "sub.127.0.0.1", "127.0.0.1.example.com"])
async def test_never_requests_another_host(site, host):
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match="not an allowed host"):
            await crawler.fetch(site.url("/page", host))
    assert site.requests == []


async def test_a_subdomain_of_an_allowed_host_is_another_host(site):
    async with ScraplingFetcher({"localhost"}, min_interval=0) as crawler:
        with pytest.raises(FetchError, match="docs.localhost is not an allowed host"):
            await crawler.fetch(site.url("/page", "docs.localhost"))
    assert site.requests == []


# 5. Every redirect is checked before it is followed, three at most.


async def test_a_redirect_off_the_site_is_refused_before_it_is_followed(site):
    # The same server under a name that is not allowed: following it would be seen.
    site.routes["/old"] = (301, {"Location": site.url("/new", "localhost")}, b"")
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match="localhost is not an allowed host"):
            await crawler.fetch(site.url("/old"))
    assert site.paths == ["/robots.txt", "/old"]


async def test_a_redirect_into_a_forbidden_path_is_refused(site):
    site.routes["/old"] = (302, {"Location": "/private/x"}, b"")
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match="robots.txt disallows"):
            await crawler.fetch(site.url("/old"))
    assert "/private/x" not in site.paths


async def test_three_redirects_are_followed_and_a_fourth_is_not(site):
    hops = {f"/{n}": (302, {"Location": f"/{n + 1}"}, b"") for n in range(4)}
    site.routes |= hops | {"/4": PAGE}
    async with fetcher() as crawler:
        assert (await crawler.fetch(site.url("/1"))).url == site.url("/4")
        site.requests.clear()
        with pytest.raises(FetchError, match="more than 3 redirects"):
            await crawler.fetch(site.url("/0"))
    assert site.paths == ["/0", "/1", "/2", "/3"]


# 6. Only the listed pages: links on them are never followed.


async def test_links_on_a_page_are_not_followed(site):
    links = b'<a href="/b">b</a><img src="/c.png"><link rel="next" href="/d">'
    site.routes |= {"/a": (200, {"Content-Type": "text/html"}, links), "/b": PAGE}
    async with fetcher() as crawler:
        pages = await crawler.fetch_all([site.url("/a")])
    assert list(pages) == [site.url("/a")]
    assert site.paths == ["/robots.txt", "/a"]


# 7. We say who we are, and never pose as a browser.


async def test_every_request_carries_our_name_and_nothing_of_a_browser(site):
    site.routes["/page"] = PAGE
    async with fetcher() as crawler:
        await crawler.fetch(site.url("/page"))
    assert site.paths == ["/robots.txt", "/page"]
    for _, headers, _ in site.requests:
        sent = {name.lower(): value for name, value in headers.items()}
        assert sent["user-agent"] == USER_AGENT
        assert not any(name.startswith(("sec-", "referer")) for name in sent)
        everything = " ".join(sent.values()).lower()
        assert not any(word in everything for word in ("mozilla", "chrome", "safari", "google"))


# 8. A page has a size limit and a time limit.


async def test_the_default_limits_are_the_current_ones():
    crawler = ScraplingFetcher({HOST})
    assert crawler._max_bytes == MAX_BYTES == 5 * 1024 * 1024
    assert crawler._session_manager._default_timeout == TIMEOUT_SECONDS == 20


async def test_refuses_a_page_whose_declared_size_is_over_the_limit(site):
    site.routes["/big"] = (200, {}, b"x" * 2048)
    async with fetcher(max_bytes=1024) as crawler:
        with pytest.raises(FetchError, match="is over"):
            await crawler.fetch(site.url("/big"))


async def test_stops_downloading_a_page_of_undeclared_size_at_the_limit(site):
    sent = []

    def endless(handler):
        handler.send_response(200)
        handler.end_headers()
        for _ in range(2000):  # 128 MB
            handler.wfile.write(b"x" * 65536)
            sent.append(65536)

    site.routes["/endless"] = endless
    async with fetcher(max_bytes=100_000) as crawler:
        with pytest.raises(FetchError, match="is over"):
            await crawler.fetch(site.url("/endless"))
    assert sum(sent) < 20_000_000  # what the socket buffers took, not the whole page


async def test_the_limit_is_on_the_page_not_on_its_compressed_copy(site):
    site.routes["/zipped"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(b"x" * 50_000))
    async with fetcher(max_bytes=10_000) as crawler:
        with pytest.raises(FetchError, match="is over"):
            await crawler.fetch(site.url("/zipped"))


async def test_gives_up_on_a_page_that_takes_too_long_and_does_not_retry(site):
    site.routes["/slow"] = lambda handler: time.sleep(1)
    async with fetcher(timeout=0.2) as crawler:
        with pytest.raises(FetchError, match="was not read"):
            await crawler.fetch(site.url("/slow"))
    assert site.paths.count("/slow") == 1


# 9. One page that fails stops the crawl, and nothing of it is handed on.


@pytest.mark.parametrize("status", [403, 404, 500])
async def test_a_failed_page_stops_the_crawl(site, status):
    site.routes |= {"/a": PAGE, "/b": (status, {}, b"no"), "/c": PAGE}
    pages = None
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match=f"/b answered {status}"):
            pages = await crawler.fetch_all([site.url(path) for path in ("/a", "/b", "/c")])
    assert pages is None
    assert site.paths == ["/robots.txt", "/a", "/b"]


async def test_a_refused_connection_is_a_failed_page(site):
    async with fetcher() as crawler:
        with pytest.raises(FetchError, match="was not read"):
            await crawler.fetch(f"http://{HOST}:1/page")


async def test_the_page_arrives_byte_for_byte(site):
    body = "<html><body><p>2021​ 徐業良</p>\r\n</body></html>".encode()
    site.routes["/page"] = (200, {"Content-Type": "text/html; charset=utf-8"}, body)
    async with fetcher() as crawler:
        page = await crawler.fetch(site.url("/page"))
    assert (page.content, page.content_type) == (body, "text/html; charset=utf-8")
