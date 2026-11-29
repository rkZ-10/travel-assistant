"""Fetch sources into dated snapshots: <policy pages folder>/snapshots/<id>.{html|pdf}, <id>.md, <id>.meta.json."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from .. import DIST_NAME, __version__
from ..config import pages_path
from .extract import EXTRACTOR_VERSION, html_to_markdown, pdf_to_markdown
from .sources import SNAPSHOT_DIR, Source

REPO_URL = "https://github.com/rkZ-10/travel-assistant"
# Honest User-Agent: who we are and where to read about it. No browser string; sites that only
# answer browsers are saved by hand instead (see sources.yaml).
UA = f"{DIST_NAME}/{__version__} (+{REPO_URL})"
ROBOTS_AGENT = DIST_NAME  # the product token above, so robots.txt rules for it apply
MIN_TEXT = 300  # less than this after extraction usually means a JS-only shell or block page

# Phrases from bot walls, CDN challenges and consent screens. Only checked near the top of the
# page or on short pages, so a real policy page that mentions "captcha" in its footer still passes.
_BLOCK_PHRASES = re.compile(
    r"access denied|request (?:was )?blocked|you have been blocked|are you a (?:human|robot)|"
    r"verify you are human|captcha|enable javascript|javascript is (?:disabled|required)|"
    r"attention required|checking your browser|pardon our interruption|403 forbidden|"
    r"too many requests|unusual traffic|we value your privacy|manage (?:cookie )?consent",
    re.I,
)


def check_content(md: str) -> None:
    """Raise if extracted text looks like a block page, consent wall or empty shell."""
    if len(md) < MIN_TEXT:
        raise ValueError(
            f"only {len(md)} chars of text extracted — page may need JavaScript or blocked the request"
        )
    head = md[:800]
    if (m := _BLOCK_PHRASES.search(head)) or (len(md) < 4000 and (m := _BLOCK_PHRASES.search(md))):
        raise ValueError(f"looks like a block or consent page (found {m.group(0)!r}), not policy text")
    has_structure = re.search(r"^#{1,6} ", md, re.M) or re.search(r"^\|", md, re.M)
    if not has_structure and len(md) < 1500:
        raise ValueError("no headings or tables and very little text — probably not the policy page")


@dataclass
class Snapshot:
    source_id: str
    fetched_at: str
    markdown: str
    page_title: str | None
    content_type: str
    extractor_version: int = 1


@dataclass
class FetchReport:
    source_id: str
    # fetched (over HTTP) | read (a hand-saved file; never fetched) | cached | re-extracted
    # | not saved (a hand-saved page that isn't there yet) | failed
    status: str
    detail: str = ""


def _meta_path(d: Path, sid: str) -> Path:
    return d / f"{sid}.meta.json"


def load_snapshot(source: Source, snap_dir: Path = SNAPSHOT_DIR) -> Snapshot | None:
    meta_p, md_p = _meta_path(snap_dir, source.id), snap_dir / f"{source.id}.md"
    if not (meta_p.exists() and md_p.exists()):
        return None
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    return Snapshot(
        source.id, meta["fetched_at"], md_p.read_text(encoding="utf-8"),
        meta.get("page_title"), meta.get("content_type", ""),
        meta.get("extractor_version", 1),
    )


def reextract_snapshot(source: Source, snap_dir: Path = SNAPSHOT_DIR) -> Snapshot | None:
    """Re-run extraction on the saved raw page (after an extractor upgrade). Keeps fetched_at:
    the content is as old as when it was captured, not when we re-parsed it."""
    meta_p = _meta_path(snap_dir, source.id)
    raw_p = next((p for p in (snap_dir / f"{source.id}.html", snap_dir / f"{source.id}.pdf") if p.exists()), None)
    if not (meta_p.exists() and raw_p):
        return None
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    md, title, ctype = _extract(raw_p.read_bytes(), meta.get("content_type", ""), str(raw_p))
    (snap_dir / f"{source.id}.md").write_text(md, encoding="utf-8")
    meta.update(page_title=title or meta.get("page_title"), chars=len(md), extractor_version=EXTRACTOR_VERSION)
    meta_p.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return Snapshot(source.id, meta["fetched_at"], md, meta.get("page_title"), ctype, EXTRACTOR_VERSION)


def _extract(raw: bytes, content_type: str, hint: str) -> tuple[str, str | None, str]:
    is_pdf = "pdf" in content_type or raw[:5] == b"%PDF-" or hint.lower().endswith(".pdf")
    if is_pdf:
        return pdf_to_markdown(raw), None, "application/pdf"
    html = raw.decode("utf-8", errors="replace")
    md, title = html_to_markdown(html)
    return md, title, "text/html"


def make_client() -> httpx.Client:
    return httpx.Client(timeout=45, follow_redirects=True, headers={"User-Agent": UA})


class RobotsDisallowed(PermissionError):
    pass


def robots_refusal(url: str, client: httpx.Client) -> str | None:
    """Why robots.txt rules out fetching `url`, or None if it's allowed (RFC 9309):

    - robots.txt unreachable, timed out, or 5xx: disallowed (we can't tell what the site wants);
    - 4xx (no robots.txt): allowed, no rules;
    - otherwise its rules for our agent token decide.
    """
    parts = urlsplit(url)
    robots = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        resp = client.get(robots)
    except httpx.TimeoutException:
        return f"{robots} timed out, so the site's rules are unknown"
    except httpx.HTTPError as exc:
        return f"{robots} couldn't be reached ({type(exc).__name__}), so the site's rules are unknown"
    if resp.status_code >= 500:
        return f"{robots} answered {resp.status_code}, so the site's rules are unknown"
    if resp.status_code >= 400:
        return None
    parser = RobotFileParser()
    parser.parse(resp.text.splitlines())
    if not parser.can_fetch(ROBOTS_AGENT, url):
        return f"robots.txt on {parts.netloc} disallows automated fetching"
    return None


def robots_allowed(url: str, client: httpx.Client) -> bool:
    return robots_refusal(url, client) is None


def fetch_source(
    source: Source,
    snap_dir: Path = SNAPSHOT_DIR,
    client: httpx.Client | None = None,
) -> Snapshot:
    if source.file:
        path = source.file_path()
        if not path.exists():
            where = f"open {source.url} in a browser and save it as" if source.url else "add"
            raise FileNotFoundError(f"{where} {pages_path(source.file)}")
        raw, ctype = path.read_bytes(), ""
        hint = str(path)
    else:
        own = client is None
        client = client or make_client()
        try:
            if refusal := robots_refusal(source.url, client):  # type: ignore[arg-type]
                raise RobotsDisallowed(
                    f"Not fetched: {refusal}. Open {source.url} in a browser, save it under "
                    f"{pages_path('manual/')} and add a `file:` entry")
            resp = client.get(source.url)  # type: ignore[arg-type]
            resp.raise_for_status()
        finally:
            if own:
                client.close()
        raw, ctype, hint = resp.content, resp.headers.get("content-type", ""), source.url or ""

    md, title, ctype = _extract(raw, ctype, hint)
    try:
        check_content(md)
    except ValueError as exc:
        if source.file and source.url:
            raise ValueError(f"{exc}. Re-save {source.url} as {pages_path(source.file)}") from None
        raise

    snap_dir.mkdir(parents=True, exist_ok=True)
    ext = "pdf" if ctype == "application/pdf" else "html"
    (snap_dir / f"{source.id}.{ext}").write_bytes(raw)
    (snap_dir / f"{source.id}.md").write_text(md, encoding="utf-8")
    # A saved copy is as fresh as the day it was saved, not the day it was ingested.
    when = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) if source.file else datetime.now(timezone.utc)
    fetched_at = when.isoformat(timespec="seconds")
    _meta_path(snap_dir, source.id).write_text(
        json.dumps(
            {
                "source_id": source.id,
                "location": source.location,
                "fetched_at": fetched_at,
                "content_type": ctype,
                "page_title": title,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "chars": len(md),
                "extractor_version": EXTRACTOR_VERSION,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return Snapshot(source.id, fetched_at, md, title, ctype, EXTRACTOR_VERSION)


def fetch_all(
    sources: list[Source],
    snap_dir: Path = SNAPSHOT_DIR,
    refresh: bool = False,
    max_age_days: int = 30,
    client: httpx.Client | None = None,
) -> list[FetchReport]:
    reports = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    for s in sources:
        existing = load_snapshot(s, snap_dir)
        reextracted = False
        if existing and existing.extractor_version != EXTRACTOR_VERSION:
            existing = reextract_snapshot(s, snap_dir) or existing
            reextracted = existing.extractor_version == EXTRACTOR_VERSION
        if not existing:
            stale = True
        elif s.file:  # local files are cheap to read: re-read whenever a newer copy has been saved
            path = s.file_path()
            saved = datetime.fromisoformat(existing.fetched_at).timestamp()
            stale = not path.exists() or int(path.stat().st_mtime) > saved  # fetched_at is whole seconds
        else:
            stale = datetime.fromisoformat(existing.fetched_at) <= cutoff
        if not refresh and not stale:
            status = "re-extracted" if reextracted else "cached"
            reports.append(FetchReport(s.id, status, existing.fetched_at[:10]))
            continue
        note = " (keeping older snapshot)" if existing else ""
        if s.file and not s.file_path().exists():
            where = f"save {s.url} from a browser as" if s.url else "add"
            reports.append(FetchReport(s.id, "not saved", f"{where} {pages_path(s.file)}{note}"))
            continue
        try:
            snap = fetch_source(s, snap_dir, client)
            if s.file:
                reports.append(FetchReport(s.id, "read", f"{pages_path(s.file)}, {len(snap.markdown)} chars"))
            else:
                reports.append(FetchReport(s.id, "fetched", f"{len(snap.markdown)} chars"))
        except Exception as exc:  # noqa: BLE001 - report and keep going
            reports.append(FetchReport(s.id, "failed", f"{exc.__class__.__name__}: {exc}{note}"))
    return reports
