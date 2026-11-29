"""Which airlines the policy index covers, and what to tell the user about the rest.

A fresh install indexes only the sources it can fetch itself (Akasa, Alliance Air, DGCA); the
others need a page saved from a browser. search_policies must say so instead of answering an
IndiGo question with another airline's passages.
"""
from __future__ import annotations

import re

from ..config import ingest_command, pages_path, rag_command
from ..models import PolicyCoverage
from .sources import AIRLINE_NAMES, Source

# Longest names first, so "Air India Express" isn't read as "Air India".
_NAMES: list[tuple[str, str]] = sorted(
    [
        ("air india express", "IX"), ("air india", "AI"), ("indigo", "6E"), ("akasa", "QP"),
        ("spicejet", "SG"), ("spice jet", "SG"), ("alliance air", "9I"), ("star air", "S5"),
        ("fly91", "IC"), ("fly 91", "IC"), ("dgca", "DGCA"),
    ],
    key=lambda p: -len(p[0]),
)
# IATA codes only when written in capitals as a word ("6E", "AI"), so ordinary words don't match.
_CODES = re.compile(r"(?<![\w-])(6E|AI|IX|QP|SG|9I|S5|IC)(?![\w-])")


def airlines_in_query(query: str) -> list[str]:
    """Airline codes named in a natural-language query, in order of first mention."""
    found: list[tuple[int, str]] = []
    text = query.lower()
    for label, code in _NAMES:
        for m in re.finditer(rf"(?<!\w){re.escape(label)}(?!\w)", text):
            found.append((m.start(), code))
        text = re.sub(rf"(?<!\w){re.escape(label)}(?!\w)", lambda m: " " * len(m.group(0)), text)
    found += [(m.start(), m.group(1)) for m in _CODES.finditer(query)]
    return list(dict.fromkeys(code for _, code in sorted(found)))


def name(code: str) -> str:
    if code == "DGCA" or code not in AIRLINE_NAMES:
        return code
    return f"{AIRLINE_NAMES[code]} ({code})"


SAVE_PAGES_HINT = (
    f"{rag_command('save-pages')} opens each browser-only page and files the copy the user saves."
)


def how_to_add(source: Source) -> str:
    if source.file and source.url and not source.file_path().exists():
        return f"save {source.url} from a browser as {pages_path(source.file)}, then run {ingest_command()}"
    if source.file and not source.file_path().exists():
        return f"add {pages_path(source.file)}, then run {ingest_command()}"
    return f"run {ingest_command()}"


def coverage(
    requested: list[str], indexed: set[str], sources: list[Source], inferred: bool = False
) -> PolicyCoverage:
    missing = [a for a in requested if a not in indexed]
    message = None
    if missing:
        parts = []
        for code in missing:
            configured = [s for s in sources if s.airline == code]
            if configured:
                steps = "; ".join(dict.fromkeys(how_to_add(s) for s in configured))
                parts.append(f"{name(code)}: not indexed yet. To add it: {steps}.")
            else:
                parts.append(f"{name(code)}: no policy sources are configured for this airline.")
        message = (
            "No policy passages for " + ", ".join(name(c) for c in missing) + ". The passages "
            "returned don't cover their rules, so say they weren't checked; don't use another "
            "airline's rules or guess. " + " ".join(parts)
        )
        if any(s.file and s.url for s in sources if s.airline in missing):
            message += f" {SAVE_PAGES_HINT}"
    return PolicyCoverage(
        requested=requested,
        requested_from_query=inferred and bool(requested),
        indexed_airlines=sorted(indexed),
        not_indexed=missing,
        message=message,
    )
