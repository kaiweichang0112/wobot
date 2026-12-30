# Test design: Scrapling and Markdown against the current ingestion

Status: proposed, 2026-12-30. Nothing here has been run on the real sites.

The question is whether crawling with [Scrapling](https://github.com/D4Vinci/Scrapling),
keeping each page as Markdown and splitting the Markdown into chunks would make Wobot more
accurate or faster than what `wobot-ingest` does today.

## What the code already settles

Read from `main` at `39a5720` and from Scrapling 0.5.4's source.

- **It cannot make a spoken reply faster by crawling faster.** Pages are fetched by a
  monthly job. A question only searches chunks already stored (`knowledge/search.py`), so
  the crawler is not on that path. Chunking can change a reply's speed only through how
  many tokens the answer model reads; the test measures that.
- **Markdown cannot replace the GRC records.** "List every talk since 2024" and looking a
  person up by name are database queries over typed records (`knowledge/lists.py`,
  `records_named`), not searches over chunks. The most Markdown could replace is the
  chunks of prose pages, or all chunks while the records stay.
- **Scrapling has no chunker.** It yields Markdown; a splitter is ours to choose, so the
  test compares two chunkings as much as two crawlers.
- **Its defaults break this repository's crawling rules.** `robots_txt_obey` is off, the
  fetcher presents itself as Chrome, `ContentSpider` follows every link, there is no delay,
  and robots rules are matched for `*` rather than our own agent. Each can be configured.

| | Current | Scrapling and Markdown |
| --- | --- | --- |
| Fetch | `httpx2`, listed pages only, robots.txt, one request a second, own user agent | `curl_cffi` or a browser; the same rules only when configured |
| Page to text | A parser per page type; site chrome removed; model reads images | Whole `<body>` through `markdownify`; menus and footers stay; an image is its alt text and address |
| Chunks | List blocks by year and category, sections by heading, 500 tokens and at most 800, table rows repeating their header | Whatever splitter we add |
| Lists and names | Typed records | None |

### Offline probe

Scrapling's converter was run on the 13 synthetic pages in `tests/knowledge`. It is a check
of the format, not a result about quality.

- Tables, lists and links survive.
- Level 1 and 2 headings come out underlined (`====`, `----`), not as `#`. A splitter that
  looks for `#` alone would miss them, so both Markdown arms use a CommonMark parser.
- In the fixtures that copy GRC's structure, years are plain paragraphs, so "2022" does not
  become a heading over the students of 2022.
- Text under `aria-hidden="true"` or `display:none` is dropped. Folded sections on the real
  pages could lose their answers this way; stage 1 checks it.
- The parser and `markdownify` alone install in 2 MB. The `rag` extra, which adds the
  fetchers, takes 403 MB, before any browser download.

## Arms

All arms read the **same saved HTML**, so a difference comes from the text and the chunks,
not from a page that changed between crawls.

| Arm | Text | Chunks |
| --- | --- | --- |
| A. Current | Current parsers, no image readings | Current strategies |
| B. Markdown as shipped | Scrapling's `<body>` Markdown | Split by heading, then by paragraph to 500 tokens, at most 800; heading path as header |
| C. Markdown tuned | Scrapling with a content selector per site, and repeated chrome removed | As B, with table rows repeating their header, and years promoted to headings |
| A+. Current with images (optional) | A and the vision model's readings | Current strategies |

B is what adopting the tool costs least; C is the best case for the idea. A leaves image
readings out because the same vision step could be added to any arm. A+ shows what those
readings are worth on their own.

Held equal: `text-embedding-3-small`, exact cosine search, 15 passages, the answer model
and its prompt. The product catalog and the PDFs are not web pages; they stay out of the
main comparison.

## Pages

The proposal is to keep today's list (`knowledge/profiles.py`) for every arm.

**robots.txt could not be read for any of these hosts**, because the cloud environment
blocks them. No page is fetched until its robots.txt is read and allows it.

| Subject | Page | Note |
| --- | --- | --- |
| GRC | `https://www.grc.yzu.edu.tw` | Home, address, phone |
| GRC | `https://www.grc.yzu.edu.tw/徐業良yehlianghsu` | Profile |
| GRC | `https://www.grc.yzu.edu.tw/publications` | Papers, books, patents |
| GRC | `https://www.grc.yzu.edu.tw/projects` | Projects by year |
| GRC | `https://www.grc.yzu.edu.tw/students-masters` | Master's graduates |
| GRC | `https://www.grc.yzu.edu.tw/students-masters/students-phd` | PhD graduates |
| GRC | `https://www.grc.yzu.edu.tw/speeches` | About 280 talks |
| SEDA G-Tech | `https://www.seda-gtech.com.tw` | Home, products, contact |
| SEDA G-Tech | `https://www.seda-gtech.com.tw/資深的新創公司` | Company page: two images and no text, so only A+ can read it |
| WhizPad | `https://www.seda-gtech.com.tw/whizpad` | Product page |
| WhizToys | `https://www.seda-gtech.com.tw/whiztoys` | Product page |
| WhizToys | `https://docusaurus.seda-gtech.com.tw/docs/whiztoys/…` | Every page the sitemap lists under this path |

The documentation pages the repository already names are `intro`, `hardware/`,
`hardware/ble-profile`, `software/`, `software/unity` and `operation/operation-tutorial`.
The full list comes from the sitemap once the host is reachable.

- **PDFs, outside the comparison:** the WhizPad catalog (Google Drive), and the WhizToys
  catalog and manual (`www.seda-gtech.com.tw/_files/…`). Scrapling's Markdown covers HTML
  only, so the current PDF reader stays in every outcome.
- **Still excluded, as decided before:** GRC courses and activities, textbook chapters and
  the archive; G-Tech's security policy and privacy notice; the docs' tag, category and
  English pages.
- **Not included:** no separate official site for WhizPad or WhizToys turned up in a web
  search. The App Store page of WhizPad Home, the Taiwan Excellence award page and trade
  show listings did; they are other parties' sites.

The first run also compares each sitemap with this list, so a page added since is reported
for a decision rather than crawled.

## Questions

| Set | Questions | Use |
| --- | --- | --- |
| Tuning | 16 already labelled in `eval/gold`: CASE-001, 002, 003, 009, 011, 012, 013, ITEM-01 to 08, KN-102 | Build and adjust C |
| Decision | 40 new: GRC 12, G-Tech 6, WhizPad 8, WhizToys 14 | Decide; run once, after C is frozen |
| Images | 4 new, answered only by a picture | Reported apart |
| Unanswerable | 4 new, which the pages do not answer | Stage 3 only |

The decision set is new because the current chunking was already tuned on the old
questions. It mixes single facts, one item out of a long list, specifications in tables and
answers that need two passages, in the words people would say aloud.

**Labels.** Today's labels name records, which Markdown chunks do not have. Here a label is
the page and a short verbatim quote that holds the answer, with `any_of` where several
quotes each suffice. It is matched in a chunk's text after removing Markdown marks, spaces
and full-width differences. Where a tuning label names only a heading, a quote is added.

**Who writes them.** Claude drafts the questions. A person fills in the quotes from the
live page, since a label taken from parser or model output would favour the arm it came
from. Kevin reviews and approves every reference answer before stage 2; questions without
his approval are not scored.

## Stages

Each stage can end the test.

1. **Fetch and coverage. No paid calls.**
   - Read robots.txt and the sitemaps, then save each allowed page once.
   - Fetch each page once more with Scrapling, configured to the current rules (robots.txt,
     one request a second, our user agent, listed pages only, no stealth), and compare the
     text of the two copies. If plain HTTP returns the whole text, no browser is needed.
   - Per arm: time to fetch and to parse; how many quotes appear in any chunk, and whole in
     one chunk; share of tokens that are menus, footers or repeats; chunk count and sizes.
2. **Retrieval. Embeddings only.** Load each arm as its own version in a throwaway local
   PostgreSQL.
   - Main measure: the share of questions whose every quote is found within the same number
     of tokens, set to the median that A's 15 passages take on the tuning set. Equal passage
     counts would favour the arm with longer chunks.
   - Also: recall at 5 and 15, MRR, tokens read, and p50 and p95 search time.
3. **Answers. Paid; only if the candidate wins stage 2.** A against the candidate, to check
   that better passages give better replies, on the 40 decision and 4 unanswerable questions, three plays each with the production
   answer prompt. Correctness and faithfulness are graded by the existing judge on one play
   each, and a person reads every question where the arms differ. Time to first token and
   total time are recorded.

## Decision rule

Set before any result is seen. The better of B and C on the tuning set becomes the one
candidate that faces A; the other is reported but decides nothing. On the 40 decision
questions, count those only one of the two gets right in stage 2's main measure and apply
an exact sign test (for example 6 to 0, 8 to 1 or 10 to 2 gives p < 0.05).

| Outcome | Action |
| --- | --- |
| The candidate wins at p < 0.05, loses no subject by more than one question, its search p95 is within 10% of A's, and stage 3 finds its answers no worse | Propose Markdown for the page types where it won; keep typed records, images and PDFs as they are |
| No significant difference | Keep the current pipeline: switching costs work and gains nothing shown |
| A wins | Keep the current pipeline |
| Scrapling reads text the current fetcher cannot | Consider it as the fetcher for those pages, whatever the chunking result |

Forty questions detect only a large difference. A smaller one that matters would need more
labelled questions, not more runs.

## Cost

List prices: `text-embedding-3-small` US$0.02 per million tokens
([OpenAI](https://developers.openai.com/api/docs/models/text-embedding-3-small)); the other
models as in `eval/candidates.py`, checked 2026-10-01. Token counts marked "assumed" are
replaced by real counts after stage 1, and the estimate is confirmed again before paying.

| Step | Basis | Estimate |
| --- | --- | --- |
| Stage 1 | No provider calls | US$0 |
| Stage 2, embeddings | 3 arms, at most 500,000 tokens each (assumed) | US$0.03 |
| Stage 2, talk fields for A | Not needed for its chunks; US$0.05 if the full pipeline is run (measured before) | US$0 to 0.05 |
| Stage 3, answers | 2 arms × 44 questions × 3 plays, at US$0.57 per 1,000 turns (measured) | US$0.15 |
| Stage 3, judge | 88 replies, 15,000 tokens in and 2,000 out each (assumed), `gpt-6.1-sol` | US$4.40 |
| **All stages, without images** | | **about US$5**; under US$0.10 if it ends at stage 2 |
| Optional A+ | 100 pictures (assumed), 2,500 tokens in and 1,200 out each (assumed) | US$1.70, at most about US$6.50 at the output cap |

No Google Cloud resource is used at any stage. Stages 2 and 3 wait for Kevin's approval.

## Needed before stage 1

Hosts to open in the cloud environment. All were refused by its network policy on
2026-12-30, and none was reached another way.

| Host | For |
| --- | --- |
| `www.grc.yzu.edu.tw` | GRC pages |
| `www.seda-gtech.com.tw` | G-Tech, WhizPad and WhizToys pages |
| `docusaurus.seda-gtech.com.tw` | WhizToys documentation |
| `openaipublic.blob.core.windows.net` | The tokenizer file that chunking needs |
| `api.openai.com` | Stages 2 and 3 |
| `static.wixstatic.com` | Pictures, A+ only |

Stages 2 and 3 also need `OPENAI_API_KEY`, set as a secret of the environment, never in the
repository or a chat.
