from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, model_validator

from ..config import CHECKOUT_ROOT, RAG_DIR, ingest_command, pages_path, rag_command

SOURCES_FILE = Path(__file__).with_name("sources.yaml")  # package data, ships in the wheel
SNAPSHOT_DIR = RAG_DIR / "snapshots"

AIRLINE_NAMES = {
    "6E": "IndiGo",
    "AI": "Air India",
    "IX": "Air India Express",
    "QP": "Akasa Air",
    "SG": "SpiceJet",
    "9I": "Alliance Air",
    "S5": "Star Air",  # no sources yet
    "IC": "Fly91",  # no sources yet
    "DGCA": "DGCA (regulator)",
}


MAX_AGE_DAYS = 60  # airline policies change; older snapshots get a re-save/re-fetch warning


def age_days(fetched_at: str, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    return (now - datetime.fromisoformat(fetched_at)).days


def staleness_warning(source: "Source", fetched_at: str, now: datetime | None = None) -> str | None:
    days = age_days(fetched_at, now)
    if days <= MAX_AGE_DAYS:
        return None
    if source.file and source.url:
        action = f"re-save {source.url} as {pages_path(source.file)}, then run {ingest_command()}"
    else:
        action = f"run {rag_command('ingest --refresh')}"
    return f"Captured {days} days ago; the policy may have changed. To update: {action}."


class Source(BaseModel):
    id: str
    airline: str
    title: str
    url: str | None = None
    file: str | None = None
    topics: list[str] = []
    note: str | None = None
    # Maintainer steps that only make sense when editing this file in a checkout (e.g. "uncomment
    # the entry below"); load_sources appends it to `note` there and drops it when installed.
    checkout_note: str | None = None
    # How a person saves a `file:` page from the browser (travel-rag save-pages). Default from the extension:
    # .pdf -> the PDF itself, anything else -> "Webpage, HTML only". `complete` = "Webpage, Complete".
    save_as: Literal["html", "complete", "pdf"] | None = None

    @model_validator(mode="after")
    def _has_location(self) -> "Source":
        # url only: fetched over HTTP. file only: read from disk. Both: read the saved copy, cite the url.
        if not (self.url or self.file):
            raise ValueError(f"source {self.id!r}: set url, file, or both")
        self.airline = self.airline.upper()
        return self

    @property
    def airline_name(self) -> str:
        return AIRLINE_NAMES.get(self.airline, self.airline)

    def file_path(self, base: Path = RAG_DIR) -> Path:
        assert self.file
        return (base / self.file).resolve()

    @property
    def save_mode(self) -> str:
        if self.save_as:
            return self.save_as
        return "pdf" if (self.file or "").lower().endswith(".pdf") else "html"

    @property
    def location(self) -> str:
        return self.url or f"rag/{self.file}"


def load_sources(path: Path = SOURCES_FILE, checkout: Path | None = CHECKOUT_ROOT) -> list[Source]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sources = [Source.model_validate(s) for s in raw.get("sources", [])]
    for s in sources:
        if checkout and s.checkout_note:
            s.note = f"{s.note} {s.checkout_note}" if s.note else s.checkout_note
        s.checkout_note = None
    ids = [s.id for s in sources]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate source ids in {path.name}: {sorted(dupes)}")
    return sources
