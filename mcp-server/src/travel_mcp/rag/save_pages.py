"""travel-rag save-pages: walk a person through saving the browser-only policy pages.

These sites block automated clients, disallow them in robots.txt, or need JavaScript, so this module
never requests them and never drives a browser. It opens each URL in the person's own browser
(`webbrowser`), says what file to save and how, watches the Downloads folder for it, checks it with
the same block-page and empty-page checks ingest uses, and only then replaces the old copy.

Standard library only for the browser and the folder watching; every side effect is injectable so
tests use a temp folder and never open a browser.
"""
from __future__ import annotations

import shutil
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..config import RAG_DIR
from .ingest import _extract, check_content
from .sources import MAX_AGE_DAYS, Source

HOW_TO_SAVE = {
    "html": 'press Ctrl+S (Cmd+S on a Mac) and choose "Webpage, HTML only"',
    "complete": 'press Ctrl+S (Cmd+S on a Mac) and choose "Webpage, Complete" (it also saves a _files folder)',
    "pdf": "save the PDF itself (the download button, or Ctrl+S in the PDF viewer); don't print to PDF",
}
EXTENSIONS = {"html": (".html", ".htm"), "complete": (".html", ".htm"), "pdf": (".pdf",)}
# Browsers write these while a download is still in progress.
PARTIAL = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")


def default_downloads() -> Path:
    return Path.home() / "Downloads"


@dataclass
class Result:
    source_id: str
    status: str  # saved | skipped
    detail: str = ""


@dataclass
class Watcher:
    """Spots a new, finished file in a folder. Polls; no third-party file-watching library."""

    folder: Path
    extensions: tuple[str, ...]
    before: dict[str, tuple[int, int]] = field(default_factory=dict)

    @staticmethod
    def listing(folder: Path) -> dict[str, tuple[int, int]]:
        if not folder.is_dir():
            return {}
        out = {}
        for p in folder.iterdir():
            try:
                st = p.stat()
            except OSError:
                continue
            out[p.name] = (st.st_mtime_ns, st.st_size)
        return out

    def start(self) -> None:
        self.before = self.listing(self.folder)

    def _candidates(self) -> list[Path]:
        now = self.listing(self.folder)
        new = [
            self.folder / name for name, sig in now.items()
            if self.before.get(name) != sig
            and (self.folder / name).is_file()
            and name.lower().endswith(self.extensions)
            and not name.lower().endswith(PARTIAL)
        ]
        return sorted(new, key=lambda p: now[p.name][0], reverse=True)

    def wait(
        self, timeout: float, poll: float = 1.0,
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
    ) -> Path | None:
        """The newest new file whose size held steady across two polls (so the download finished)."""
        start, sizes = clock(), {}
        while True:
            for p in self._candidates():
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                if size > 0 and sizes.get(p) == size:
                    return p
                sizes[p] = size
            if clock() - start >= timeout:
                return None
            sleep(poll)


def companion_dir(page: Path) -> Path:
    """The folder a "Webpage, Complete" save writes next to the page (Chrome, Edge and Firefox)."""
    return page.with_name(f"{page.stem}_files")


def pages_to_save(
    sources: list[Source], *, all_pages: bool = False, only: list[str] | None = None,
    rag_dir: Path | None = None, now: datetime | None = None,
) -> list[tuple[Source, str]]:
    """Manual (`file:`) sources that are missing or older than the freshness limit, or the ones asked for."""
    rag_dir = rag_dir or RAG_DIR
    now = now or datetime.now(timezone.utc)
    manual = [s for s in sources if s.file]
    if only:
        known = {s.id for s in manual}
        unknown = [i for i in only if i not in known]
        if unknown:
            raise ValueError(
                f"not a hand-saved source: {', '.join(unknown)}. Choose from: {', '.join(sorted(known))}"
            )
        manual = [s for s in manual if s.id in set(only)]
    out = []
    for s in manual:
        path = s.file_path(rag_dir)
        if not path.exists():
            out.append((s, "missing"))
            continue
        days = (now - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)).days
        if days > MAX_AGE_DAYS:
            out.append((s, f"saved {days} days ago, over the {MAX_AGE_DAYS}-day limit"))
        elif all_pages or only:
            out.append((s, f"saved {days} days ago"))
    return out


def validate(path: Path, mode: str) -> str | None:
    """None if the saved file is usable, else why not. Same checks ingest applies."""
    raw = path.read_bytes()
    is_pdf = raw[:5] == b"%PDF-"
    if mode == "pdf" and not is_pdf:
        return f"{path.name} isn't a PDF file. Save the PDF itself rather than the viewer page or a printout"
    if mode != "pdf" and is_pdf:
        return f"{path.name} is a PDF, but this source needs the web page saved as HTML"
    md, _, _ = _extract(raw, "application/pdf" if is_pdf else "text/html", path.name)
    try:
        check_content(md)
    except ValueError as exc:
        hint = ' Try "Webpage, Complete".' if mode == "html" and "JavaScript" in str(exc) else ""
        return f"{exc}.{hint}"
    return None


def install(new_page: Path, source: Source, rag_dir: Path, new_dir: Path | None = None) -> Path:
    """Move the checked download into place. The old copy is set aside and only deleted once the new
    one is in place; if a move fails, it's put back."""
    dest = source.file_path(rag_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest_dir = companion_dir(dest)
    backups: list[tuple[Path, Path]] = []
    try:
        for current in (dest, dest_dir) if new_dir else (dest,):
            if current.exists():
                backup = current.with_name(current.name + ".old")
                if backup.exists():
                    shutil.rmtree(backup) if backup.is_dir() else backup.unlink()
                current.rename(backup)
                backups.append((backup, current))
        shutil.move(str(new_page), str(dest))  # keeps the file's time: ingest dates the capture by it
        if new_dir:
            shutil.move(str(new_dir), str(dest_dir))
    except Exception:
        for backup, original in backups:
            if not original.exists():
                backup.rename(original)
        raise
    for backup, _ in backups:
        shutil.rmtree(backup) if backup.is_dir() else backup.unlink()
    return dest


def save_pages(
    pending: list[tuple[Source, str]], downloads: Path, *, timeout: float = 300,
    rag_dir: Path | None = None,
    open_url: Callable[[str], object] = webbrowser.open,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    poll: float = 1.0,
) -> list[Result]:
    rag_dir = rag_dir or RAG_DIR
    results = []
    for n, (src, reason) in enumerate(pending, 1):
        mode = src.save_mode
        name = Path(src.file).name  # type: ignore[arg-type]
        say(f"\n[{n}/{len(pending)}] {src.title} ({reason})")
        if not src.url:
            say(f"  No URL configured; put the file at {src.file_path(rag_dir)} yourself.")
            results.append(Result(src.id, "skipped", "no URL"))
            continue
        while True:
            say(f"  Opening {src.url} in your browser.")
            say(f"  In the browser, {HOW_TO_SAVE[mode]}.")
            say(f"  Save it as {name} (any name works; it's renamed) into {downloads}")
            watcher = Watcher(downloads, EXTENSIONS[mode])
            watcher.start()
            open_url(src.url)
            say(f"  Waiting up to {int(timeout)} s for a new {'/'.join(EXTENSIONS[mode])} file... (Ctrl+C to stop)")
            page = watcher.wait(timeout, poll, sleep, clock)
            files_dir = None
            if page is None:
                problem = f"no new {'/'.join(EXTENSIONS[mode])} file appeared in {downloads} within {int(timeout)} s"
            else:
                say(f"  Found {page.name}; checking it...")
                if mode == "complete":
                    files_dir = companion_dir(page)
                    for _ in range(10):  # browsers may finish the folder just after the page
                        if files_dir.is_dir():
                            break
                        sleep(poll)
                    if not files_dir.is_dir():
                        say(f"  (No {files_dir.name} folder next to it; keeping just the page.)")
                        files_dir = None
                problem = validate(page, mode)
            if problem is None:
                dest = install(page, src, rag_dir, files_dir)
                extra = f" and {companion_dir(dest).name}/" if files_dir else ""
                say(f"  Saved as {dest}{extra}.")
                results.append(Result(src.id, "saved", str(dest)))
                break
            say(f"  Not saved: {problem}")
            if page is not None:
                say(f"  (The rejected file stays in {downloads}; your current copy is unchanged.)")
            if ask("  Retry (r) or skip (s)? [r/s] ").strip().lower().startswith("r"):
                continue
            results.append(Result(src.id, "skipped", problem))
            break
    return results


def summary(results: list[Result]) -> str:
    if not results:
        return "Nothing to save: every hand-saved page is present and fresh."
    lines = [f"  {'saved  ' if r.status == 'saved' else 'skipped'} {r.source_id}"
             + (f": {r.detail}" if r.status == "skipped" else "") for r in results]
    saved = sum(r.status == "saved" for r in results)
    return f"Saved {saved} of {len(results)}:\n" + "\n".join(lines)
