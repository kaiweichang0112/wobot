"""Stage 1 of the crawl test: fetch the listed pages with Scrapling, turn them into
Markdown, and compare that with the pages and with the current parsers. No provider calls.

    uv run python eval/comparisons/scrapling_stage1.py [--saved]

Pages are saved under .data/scrapling-stage1/ (gitignored: the crawl never enters git);
`--saved` compares the last crawl again without requesting anything.
"""

import argparse
import asyncio
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path
from urllib.parse import urlsplit

import tiktoken
from bs4 import BeautifulSoup, Comment
from scrapling.engines.toolbelt.custom import Response

from wobot.knowledge.grc import PARSERS, content_blocks, site_chrome
from wobot.knowledge.gtech import is_doc
from wobot.knowledge.profiles import (
    DOCS_HOST,
    DOCS_PREFIX,
    DOCS_SITEMAP,
    GRC_EXCLUDED,
    GRC_HOST,
    GRC_PAGES,
    GRC_SITEMAP,
    GTECH_EXCLUDED,
    GTECH_HOST,
    GTECH_PAGES,
    GTECH_SITEMAP,
)
from wobot.knowledge.records.grc import PUBLICATION_CATEGORIES
from wobot.knowledge.records.lectures import LECTURE_CATEGORIES, split_lectures
from wobot.knowledge.sources.scrapling_fetcher import ScraplingFetcher
from wobot.knowledge.sources.sitemaps import sitemap_urls, unlisted_pages
from wobot.knowledge.sources.wix import Block, page_blocks

OUT = Path(__file__).parents[2] / ".data" / "scrapling-stage1"
DOCS_BODY = "article .theme-doc-markdown"
TOPICS = {
    "GRC and Prof. Hsu": ("grc_home", "grc_profile"),
    "Talks": ("grc_speeches",),
    "Theses": ("grc_students_master", "grc_students_phd"),
    "Projects": ("grc_projects",),
    "Publications": ("grc_publications",),
    "G-Tech": ("gtech_home", "gtech_about"),
    "WhizPad": ("gtech_whizpad",),
    "WhizToys": ("gtech_whiztoys",),
    "WhizToys docs": ("docs_",),
}
Item = tuple[object, ...]  # what both sides must agree on, its year or category first


# --- Fetch ------------------------------------------------------------------------------


async def crawl() -> None:
    """Every listed page, or an error and nothing saved."""
    async with ScraplingFetcher({GRC_HOST, GTECH_HOST, DOCS_HOST}) as fetcher:
        names = {page.url: f"grc_{page.parser}" for page in GRC_PAGES}
        names |= {page.url: f"gtech_{page.key}" for page in GTECH_PAGES}
        for url in filter(is_doc, await sitemap_urls(fetcher, DOCS_SITEMAP)):
            path = urlsplit(url).path.removeprefix(DOCS_PREFIX).strip("/")
            names[url] = f"docs_{path.replace('/', '_')}"
        pages = await fetcher.fetch_all(names)
        notes = await unlisted_pages(
            fetcher, GRC_SITEMAP, [p.url for p in GRC_PAGES], GRC_EXCLUDED
        ) + await unlisted_pages(
            fetcher, GTECH_SITEMAP, [p.url for p in GTECH_PAGES], GTECH_EXCLUDED
        )
    OUT.mkdir(parents=True, exist_ok=True)
    for url, page in pages.items():
        (OUT / f"{names[url]}.html").write_bytes(page.content)
    listing = {names[url]: {"listed": url, "served": page.url} for url, page in pages.items()}
    (OUT / "pages.json").write_text(json.dumps(listing, ensure_ascii=False, indent=1))
    print(f"fetched {len(pages)} of {len(names)} listed pages", *notes, sep="\n  ")


# --- Markdown ---------------------------------------------------------------------------


def markdown(html: bytes, url: str, selector: str | None = None) -> str:
    """Scrapling's own conversion, from the saved bytes."""
    page = Response(url, html, 200, "OK", {}, {}, {}, encoding="utf-8")
    return page.markdown(selector, main_content_only=True)


def plain(line: str) -> str:
    """A Markdown line without images, link targets and heading marks."""
    line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    return re.sub(r"^#+\s", "", re.sub(r"<(https?://[^>]+)>", r"\1", line)).strip()


def key(text: str) -> str:
    """Text as compared: no spaces, zero-width characters or Markdown marks."""
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\s\\*_`|#>\-=\u200b-\u200d\u2060\ufeff]+", "", text)


def lost_text(html: bytes, converted: str) -> list[str]:
    """The page's text that its Markdown does not hold."""
    soup = BeautifulSoup(html, "lxml")
    for node in soup(["script", "style", "noscript", "template"]):
        node.decompose()
    texts = [t for t in soup.body.find_all(string=True) if not isinstance(t, Comment) and key(t)]
    held = key(converted)
    return [text.strip() for text in texts if key(text) not in held]


def lines_and_items(converted: str) -> Iterator[tuple[bool, str]]:
    """(is a list item, its text), an item's continuation lines joined to it."""
    item: str | None = None
    for line in converted.split("\n"):
        if match := re.match(r"\s*(?:\d+\.|[*+-])\s+(.*)", line):
            if item is not None:
                yield True, plain(item)
            item = match[1]
        elif item is not None and line.startswith("  ") and line.strip():
            item += " " + line.strip()
        elif line.strip():
            if item is not None:
                yield True, plain(item)
            item = None
            yield False, plain(line)
    if item is not None:
        yield True, plain(item)


# --- The GRC lists, read from the Markdown by its order alone ----------------------------


def markdown_students(converted: str) -> list[Item]:
    year, name, titled, items = None, "", False, []
    for line in filter(None, map(plain, converted.split("\n"))):
        if re.fullmatch(r"\d{4}", key(line)):
            year = int(key(line))
        elif match := re.match(r"(?:論文名稱|Thesis title)\s*[:：]\s*(.*)", line, re.IGNORECASE):
            if year and not titled:  # a thesis may have a Chinese title, an English one or both
                items.append((year, key(name), key(match[1])))
            titled = True
        elif key(line) != "電子全文":
            name, titled = line, False
    return items


def markdown_projects(converted: str) -> list[Item]:
    year, title, items = None, "", []
    for line in filter(None, map(plain, converted.split("\n"))):
        if match := re.match(r"(\d{4})\s*Research projects$", line, re.IGNORECASE):
            year, title = int(match[1]), ""
        elif year and re.search(r"\d{4}/+\d+/+\d+\s*[~～]", line):
            items.append((year, key(title), key(line)))
            title = ""
        elif year:
            title = title or line
    return items


def markdown_talks(converted: str) -> list[Item]:
    category = year = None
    items = []
    for is_item, text in lines_and_items(converted):
        if not is_item and text in LECTURE_CATEGORIES:
            category, year = LECTURE_CATEGORIES[text], None
        elif not is_item and re.fullmatch(r"\d{4}(\s*[~～-]\s*\d{4})?", text):
            year = text
        elif is_item and category and not MENU_ENTRY.fullmatch(text):
            items.append((year, category, key(text)))
    return items


# The page's own menu, which Markdown shows as one more list after the last year.
MENU_ENTRY = re.compile(r"\d{4}(~\d{4})?|(Keynote/plenary|Invited) speeches(/lectures)?")


def markdown_publications(converted: str) -> list[Item]:
    category, items = None, []
    for is_item, text in lines_and_items(converted):
        if not is_item and text in PUBLICATION_CATEGORIES:
            category = text
        elif is_item and category:
            items.append((category, key(text)))
    return items


# --- The same lists, as the current parsers read them -------------------------------------


def parsed_items(name: str, blocks: Sequence[Block]) -> tuple[list[Item], list[str]]:
    if name == "speeches":
        talks = split_lectures(blocks)
        items = [(e.year_block, e.category, key(e.raw_text)) for e in talks.entries]
        return items, talks.problems
    parsed = PARSERS[name][0](blocks)
    rows = [(draft.fields, draft.raw) for draft in parsed.drafts]
    if name == "publications":
        return [(f["category"], key(raw["text"])) for f, raw in rows], parsed.problems
    if name == "projects":
        items = [
            (f["year"], key(f["title_zh"] or f["title_en"]), key(raw["lines"][-1]))
            for f, raw in rows
        ]
        return items, parsed.problems
    items = [
        (f["graduation_year"], key(f["name"]), key(f["thesis_title_zh"] or f["thesis_title_en"]))
        for f, _ in rows
    ]
    return items, parsed.problems


LISTS = {
    "students_master": markdown_students,
    "students_phd": markdown_students,
    "projects": markdown_projects,
    "speeches": markdown_talks,
    "publications": markdown_publications,
}


# --- Report -------------------------------------------------------------------------------


def compare() -> None:
    pages = json.loads((OUT / "pages.json").read_text())
    html = {name: (OUT / f"{name}.html").read_bytes() for name in pages}
    converted = {name: markdown(body, pages[name]["served"]) for name, body in html.items()}
    for name, text in converted.items():
        (OUT / f"{name}.md").write_text(text)

    print("\nText the Markdown lost")
    for name, text in converted.items():
        print(f"  {name}: {lost_text(html[name], text) or 'none'}")

    grc = {
        p.parser: page_blocks(html[f"grc_{p.parser}"].decode(errors="replace")) for p in GRC_PAGES
    }
    chrome = site_chrome(list(grc.values()))
    print("\nGRC lists: Markdown against the current parser")
    for name, read in LISTS.items():
        theirs, problems = parsed_items(name, content_blocks(grc[name], chrome))
        ours = read(converted[f"grc_{name}"])
        verdict = "match" if ours == theirs else "MISMATCH"
        print(f"  {name}: {verdict}, parser {len(theirs)}, Markdown {len(ours)}", *problems)
        print("    per group:", dict(Counter(str(item[0]) for item in theirs)))
        print("    only the parser:", list(Counter(theirs) - Counter(ours))[:5])
        print("    only Markdown:", list(Counter(ours) - Counter(theirs))[:5])

    encoding = tiktoken.get_encoding("o200k_base")
    print("\nTokens (o200k_base): as converted, then without menus, image and link addresses")
    menus = {
        site: set.intersection(
            *(set(map(plain, t.split("\n"))) for n, t in converted.items() if n.startswith(site))
        )
        for site in ("grc_", "gtech_")
    }
    for topic, prefixes in TOPICS.items():
        names = [name for name in converted if name.startswith(prefixes)]
        cleaned = []
        for name in names:
            if name.startswith("docs_"):
                text = markdown(html[name], pages[name]["served"], DOCS_BODY)
                menu: set[str] = set()
            else:
                text = converted[name]
                # The home page keeps what every page shows, such as the address.
                menu = set() if name.endswith("_home") else menus[name.split("_")[0] + "_"]
            kept = [line for line in map(plain, text.split("\n")) if line and line not in menu]
            cleaned.append("\n".join(kept))
            (OUT / f"{name}.clean.md").write_text(cleaned[-1])
        raw = sum(len(encoding.encode(converted[name])) for name in names)
        print(f"  {topic}: {raw} → {sum(len(encoding.encode(text)) for text in cleaned)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saved", action="store_true", help="compare the last crawl again")
    if not parser.parse_args().saved:
        asyncio.run(crawl())
    compare()
