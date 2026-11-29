# Policy RAG (`rag/` + `mcp-server/src/travel_mcp/rag/`)

This answers questions like "what does cancelling an IndiGo Saver fare cost 2 days out?" or "what
compensation am I owed for denied boarding?" from **official sources only**, with citations and
capture dates.

## Sources (`mcp-server/src/travel_mcp/rag/sources.yaml`)

| Airline | Pages | How captured |
|---|---|---|
| IndiGo (6E) | Baggage, Fees & charges, Fare rules, Delays & cancellations | **Saved by hand** to `rag/manual/` (the site blocks non-browser clients) |
| Air India (AI) | Smart Fares, Baggage FAQ | Saved by hand (same reason) |
| Akasa (QP) | Baggage, FAQ | Fetched automatically |
| Air India Express (IX) | Fees & charges (mandatory-disclosure PDF), Baggage FAQ | Saved by hand: robots.txt disallows bots on its documents, and the FAQ is rendered by JavaScript |
| SpiceJet (SG) | Terms of carriage (change/cancellation fee table, baggage) | Saved by hand: an automated fetch gets an empty page or a 503 |
| Alliance Air (9I) | Domestic tariff sheet (fare rules, effective 1 Sep 2025), FAQs (Aug 2025) | Fetched automatically (PDF). The tariff sheet has an old and a current (1 Aug 2025) fee table; its `note:` says which is current |
| DGCA | CAR M-IV (denied boarding/cancellation/delay, Rev 4 2023), CAR M-II (refunds, 2019 revision; **superseded** by the 26 Mar 2026 revision) | Fetched automatically (PDF) |

Not covered (the agent says so instead of guessing): Star Air, Fly91.

`ingest` identifies itself as `india-flights-mcp/<version> (+https://github.com/rkZ-10/travel-assistant)`
and honours each site's robots.txt (agent name `india-flights-mcp`), following RFC 9309: if robots.txt
disallows the URL, **or can't be read** (network error, timeout, 5xx), the fetch stops before requesting the page and
says why and to save it from a browser instead; a 4xx means the site has no robots.txt, so no rules apply. A refused
fetch counts as failed and the older snapshot is kept. Manual saves are a person reading a public page, which robots.txt doesn't
cover.
Entries can have both `url` and `file`: the saved file is indexed, and the URL is what gets cited.
The `note:` on a source is shown with every passage from it.

## Pipeline

```
sources.yaml → ingest (fetch or read file) → extract → check → snapshot (.md + meta) → chunk → index
```

1. **Fetch** with an honest User-Agent, after checking robots.txt. Bot-blocked sites are captured with a manual browser save
   instead of spoofing a browser (see [decisions.md](decisions.md)).
2. **Extract** HTML or PDF to light markdown (`extract.py`):
   - Fee **tables become pipe rows**.
   - **Tabs** (ARIA `tabpanel`, AEM `dc:title`) and **accordions** become heading levels, and
     `<p><b>…</b></p>` lines become sub-headings. Fee pages put Domestic/International in tabs
     rather than headings, so without this every table inherited an unrelated heading.
   - Duplicate blocks are removed only within the same section, so identical tables under
     different tabs both survive.
   - Hand-rolled tabs (a trigger with `aria-controls`, `href="#id"` or an id like `triggerDomestic`
     pointing at a panel) label their panels too, so SpiceJet's Domestic and International terms
     don't blur together. A table inside a list item stays a table.
   - Forms are dropped as booking/search widgets, except a form holding most of the page:
     ASP.NET sites such as SpiceJet wrap the whole page in one `<form>`, which used to extract
     to nothing.
   - `EXTRACTOR_VERSION` makes `ingest` re-extract existing snapshots when the extractor changes,
     without re-fetching and keeping the original capture date.
3. **Check** (`check_content`) rejects JS shells, bot walls, CDN challenges and consent screens. It
   looks for block phrases near the top of the page or on short pages, plus a "no structure and
   very little text" rule. For a manual save, the error names the URL to save again.
4. **Snapshot**: `rag/snapshots/<id>.{html|pdf,md,meta.json}`. For manual saves, `fetched_at` is the
   file's save time.
5. **Chunk** (`chunk.py`): heading-aware, about 1,000 characters. Each chunk keeps its heading
   path. Long tables are split by rows with the header repeated.
6. **Index** (`index.py`, `.data/policies.sqlite3`):
   - SQLite **FTS5/BM25** for exact terms ("Flexi Plus", "4,299").
   - **`BAAI/bge-small-en-v1.5`** embeddings via fastembed (local ONNX, no API key; the model is
     cached in `.data/models`) for paraphrases. Each chunk is embedded with a contextual header
     (airline, page, section).
   - The two rankings are fused with **Reciprocal Rank Fusion** (k=60). Brute-force cosine is fine
     at about 700 chunks.
   - An airline filter always keeps DGCA rules unless `include_regulations=false`.
   - If the index was built with a different embedding model, search refuses and asks for a re-ingest.

## Coverage

A fresh install indexes only what it can fetch (Akasa, Alliance Air, DGCA); the other airlines need pages
saved from a browser. Every `search_policies` result carries `coverage`:

- `requested`: the `airlines` argument, or, if none, airlines named in the query ("IndiGo", "Air India
  Express", or a capitalised code such as `6E`). `requested_from_query` says which.
- `indexed_airlines` and `not_indexed`.
- `message` when a requested airline has no indexed pages: its rules weren't checked, plus how to add them
  (which pages to save and where) or that no sources exist for it (Star Air, Fly91).

Search is limited to the requested airlines that are covered (plus DGCA unless `include_regulations` is
false). If none are covered, only DGCA passages come back (or none), never another airline's.
`list_policy_sources` shows `indexed` and a `how_to_add` per source. `travel-rag sources` prints one status per
source (date and age, `STALE`, or `not indexed`), then the page URL and save path on indented lines for each page to
save by hand, and names `save-pages` and `ingest` once each in a summary at the end.

Commands in these messages (CLI output and the MCP tools' `how_to_add`, coverage and stale warnings alike) match
how the copy runs (`config.run_mode()`):

| Mode | Detected by | Command shown |
|---|---|---|
| checkout | this repo's source tree | `travel-rag ...` |
| uvx | its throwaway env in uv's cache (`<cache>/archive-v0/<id>`) | `uvx --from india-flights-mcp travel-rag ...`; MCP hints name the `build_policy_index` tool first |
| bundle | the Claude Desktop .mcpb: its `.venv` sits next to `manifest.json` | the uvx form (same data folder; nothing is on PATH); MCP hints name the `build_policy_index` tool first, since a bundle user may have no uv |
| path | `travel-rag` on PATH and not started by `uv run` (pip, `uv tool install`) | `travel-rag ...` |
| unknown | anything else | `travel-rag ...`, plus the uvx form once: a footer line in the CLI, a sentence in `list_policy_sources`'s description |

`travel-rag ingest` and the `build_policy_index` tool run the same routine (`rag/build.py` `ingest_and_index`):
sources.yaml only, robots.txt first, the honest User-Agent, hand-saved pages read from disk. The tool runs it in a
background thread, one run at a time, and reports its phase, including the first-run model download.

Ingest output labels hand-saved pages `read from file`, never `fetched`. A hand-saved page that isn't there yet is
`not saved` (not a failure), and the run ends with one line pointing to `save-pages`.

A source's `checkout_note` (e.g. the DGCA 2019 CAR's "save the 2026 PDF ... and uncomment the entry below") is added
to its `note` only in a checkout: installed copies can't edit `sources.yaml`, so they get just the warning.

## Freshness

- Snapshots older than **60 days** are marked `STALE` in `travel-rag sources`. Passages from them
  carry a `stale_warning` saying exactly how to update them.
- URL sources are re-fetched by `ingest` after 30 days. Manual files are re-read whenever you save
  a newer copy.

## Saving the hand-saved pages: `travel-rag save-pages`

The 9 `file:` sources (IndiGo, Air India, Air India Express, SpiceJet) are never fetched by code: a 2026-11-29
probe got timeouts from IndiGo and Air India, a robots.txt disallow and an Akamai-protected JavaScript shell from Air
India Express, and a 503 from SpiceJet. `save-pages` (`rag/save_pages.py`) makes the manual step quick without
automating it:

- picks the `file:` sources that are missing or past 60 days (`--all`, `--only ID ...` to choose);
- opens each URL with Python's `webbrowser` (the person's own browser) and prints the expected file name and how to
  save it, from the source's `save_as` (`html` "Webpage, HTML only", the default; `complete` "Webpage, Complete" for
  the IX baggage FAQ; `pdf` the PDF itself, the default for `.pdf` files);
- polls the Downloads folder (`--downloads`, `--timeout`; standard library only) for a new, finished file of that
  type (partial `.crdownload`/`.part` files ignored; size must hold steady), plus the `<name>_files` folder for
  `complete`;
- runs ingest's own extraction and `check_content` on it; a failure is explained and offers retry (reopens the page)
  or skip, and the download is left where it is;
- only then moves it into `manual/` under the configured name (the old copy is set aside and restored if the move
  fails), keeping the file's time, which ingest uses as the capture date;
- prints a summary and ingests just the saved sources unless `--no-ingest`.

It makes no HTTP requests. Tests use a temp folder for Downloads, a fake browser opener and a guard that fails on
any request.

## Commands

```powershell
cd mcp-server
python -m uv run travel-rag ingest            # fetch new/stale, re-extract on version change, rebuild index
python -m uv run travel-rag ingest --refresh  # force re-fetch
python -m uv run travel-rag sources           # dates, ages, STALE flags; suggests save-pages when hand-saved pages are due
python -m uv run travel-rag save-pages        # open each missing/stale hand-saved page in your browser, file what you save
python -m uv run travel-rag query "IndiGo Saver cancellation fee 2 days before" --airline 6E
```

## Why snapshots aren't committed

They're copies of third-party pages. `sources.yaml` is committed, and anyone can rebuild the
snapshots with `ingest` plus the manual saves.
