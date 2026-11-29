"""travel-rag: build and query the policy index from the command line."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..config import RAG_DIR, Settings, ensure_manual_dir, ingest_command, pages_path, rag_command, uvx_footer
from .build import ingest_and_index
from .coverage import name
from .index import FastEmbedder, PolicyIndex
from .ingest import fetch_all, load_snapshot
from .sources import MAX_AGE_DAYS, age_days, load_sources, staleness_warning


def _index(settings: Settings) -> PolicyIndex:
    return PolicyIndex(
        settings.data_dir / "policies.sqlite3", FastEmbedder(cache_dir=settings.data_dir / "models")
    )


def _print_reports(reports: list) -> None:
    mark = {"fetched": "+", "read": "+", "cached": "=", "re-extracted": "~", "not saved": "-", "failed": "!"}
    for r in reports:
        label = "read from file" if r.status == "read" else r.status
        print(f"  {mark[r.status]} {r.source_id:<28} {label:<14} {r.detail}")
    if unsaved := sum(r.status == "not saved" for r in reports):
        print(f"{unsaved} hand-saved page(s) not saved yet: {rag_command('save-pages')} walks you through them.")


def _phase(text: str) -> None:
    if not text.startswith("fetching"):  # the fetch is announced above, with its per-source lines
        print(f"{text[0].upper()}{text[1:]}...")


def _ingest(settings: Settings, sources: list, refresh: bool = False) -> int:
    """The same ingest as the build_policy_index tool (rag/build.py), printed as it goes."""
    print(f"Updating {len(sources)} source(s): fetching web pages, reading hand-saved files...")
    reports, counts = ingest_and_index(
        _index(settings), sources, refresh, _phase, fetch=fetch_all, after_fetch=_print_reports
    )
    print(f"Indexed {sum(counts.values())} chunks from {len(counts)} source(s).")
    failed = any(r.status == "failed" for r in reports)
    return 1 if failed and not counts else 0


def cmd_ingest(args: argparse.Namespace) -> int:
    sources = load_sources()
    if args.only:
        sources = [s for s in sources if s.id in set(args.only)]
    return _ingest(Settings.load(), sources, args.refresh)


def cmd_save_pages(args: argparse.Namespace) -> int:
    from . import save_pages as sp

    try:
        pending = sp.pages_to_save(load_sources(), all_pages=args.all, only=args.only)
    except ValueError as exc:
        print(exc)
        return 2
    if not pending:
        print(sp.summary([]) + " (Use --all to re-save them anyway.)")
        return 0
    downloads = Path(args.downloads) if args.downloads else sp.default_downloads()
    if not downloads.is_dir():
        print(f"Downloads folder not found: {downloads}. Pass --downloads <dir>.")
        return 2
    print(f"{len(pending)} page(s) to save by hand. Nothing is fetched automatically: you open and save each one.")
    print(f"Watching {downloads} for the saved files.")
    try:
        results = sp.save_pages(pending, downloads, timeout=args.timeout)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    print("\n" + sp.summary(results))
    saved = [s for s, _ in pending if any(r.source_id == s.id and r.status == "saved" for r in results)]
    if not saved:
        return 0 if results else 1
    if args.no_ingest:
        print(f"Skipping ingest (--no-ingest). Run {ingest_command()} to index them.")
        _footer()
        return 0
    print()
    return _ingest(Settings.load(), saved)


def cmd_query(args: argparse.Namespace) -> int:
    idx = _index(Settings.load())
    if idx.count() == 0:
        print(f"Index is empty; run {ingest_command()} first.")
        return 1
    for i, h in enumerate(idx.search(args.query, args.airline, top_k=args.k), 1):
        print(f"\n[{i}] {h.title} — {h.heading or '(top)'}  (score {h.score})")
        print(f"    {h.location}  · fetched {h.fetched_at[:10]}")
        if h.note:
            print(f"    NOTE: {h.note}")
        print("    " + h.text[:600].replace("\n", "\n    "))
    return 0


def cmd_sources(_: argparse.Namespace) -> int:
    in_index = _index(Settings.load()).indexed_source_ids()
    sources = load_sources()
    to_save, to_ingest, to_refresh = [], [], []
    for s in sources:
        snap = load_snapshot(s)
        stale = bool(snap and staleness_warning(s, snap.fetched_at))
        indexed = s.id in in_index
        status = f"{snap.fetched_at[:10]} ({age_days(snap.fetched_at)}d)" if snap else ""
        flag = "STALE" if stale else ("" if indexed else "not indexed")
        print(f"{s.id:<28} {s.airline:<5} {(status + ' ' + flag).strip():<24} {s.title}")
        if s.file and (stale or not s.file_path().exists()):
            to_save.append(s)
            if s.url:
                print(f"    page:    {s.url}")
            print(f"    save as: {pages_path(s.file)}")
        elif stale:
            to_refresh.append(s)
        elif not indexed:
            to_ingest.append(s)

    covered = {s.airline for s in sources if s.id in in_index}
    missing = sorted({s.airline for s in sources} - covered)
    print(f"\nIndexed: {', '.join(name(a) for a in sorted(covered)) or 'nothing yet'}")
    if missing:
        print(f"Not indexed: {', '.join(name(a) for a in missing)}")
    print(f"Policy pages folder: {RAG_DIR}")
    # One line per command, each named once.
    hints = []
    if to_save:
        hints.append(
            f"{len(to_save)} page(s) to save from a browser (missing or older than {MAX_AGE_DAYS} days): "
            f"{rag_command('save-pages')} opens each one, files the copy you save and indexes it. "
            "Or save them yourself at the paths above."
        )
    if to_ingest:
        hints.append(
            f"Run {ingest_command()} to fetch and index the other {len(to_ingest)} page(s)"
            + (", and any you saved yourself." if to_save else ".")
        )
    elif to_save:
        hints.append(f"If you save pages yourself, run {ingest_command()} afterwards to index them.")
    if to_refresh:
        hints.append(
            f"{len(to_refresh)} fetched page(s) older than {MAX_AGE_DAYS} days: run {rag_command('ingest --refresh')}."
        )
    if hints:
        print("\n" + "\n".join(hints))
    _footer()
    return 0


def _footer() -> None:
    if line := uvx_footer():
        print(f"\n{line}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="travel-rag")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="fetch sources and rebuild the index")
    p.add_argument("--refresh", action="store_true", help="re-fetch even if snapshot is fresh")
    p.add_argument("--only", nargs="+", metavar="ID", help="only fetch these source ids")
    p.set_defaults(fn=cmd_ingest)
    q = sub.add_parser("query", help="search the index")
    q.add_argument("query")
    q.add_argument("--airline", nargs="+", help="IATA codes, e.g. 6E AI")
    q.add_argument("-k", type=int, default=5)
    q.set_defaults(fn=cmd_query)
    s = sub.add_parser("sources", help="list sources and snapshot dates")
    s.set_defaults(fn=cmd_sources)
    w = sub.add_parser(
        "save-pages",
        help="open each browser-only page and file the copy you save (missing or stale ones by default)",
    )
    pick = w.add_mutually_exclusive_group()
    pick.add_argument("--all", action="store_true", help="every hand-saved page, even fresh ones")
    pick.add_argument("--only", nargs="+", metavar="ID", help="just these source ids")
    w.add_argument("--downloads", metavar="DIR", help="folder your browser saves into (default: ~/Downloads)")
    w.add_argument("--timeout", type=float, default=300, help="seconds to wait for each file (default 300)")
    w.add_argument("--no-ingest", action="store_true", help="don't run ingest afterwards")
    w.set_defaults(fn=cmd_save_pages)
    args = ap.parse_args(argv)
    ensure_manual_dir()  # `sources` tells users to save pages there
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
