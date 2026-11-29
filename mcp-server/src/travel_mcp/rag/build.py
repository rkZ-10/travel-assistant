"""Build the policy index: the one ingest routine behind `travel-rag ingest` and the MCP tool.

`ingest_and_index` is what both run: fetch_all over sources.yaml (robots.txt first, the honest User-Agent,
hand-saved pages read from disk), then rebuild the index. `IndexBuilder` runs it for the MCP tool in a
background thread, one run at a time, and keeps a state that list_policy_sources reports.

There is no way to pass a URL or a source in: the tool always builds from `load_sources()`, the package's
own sources.yaml.
"""
from __future__ import annotations

import threading
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..models import IndexBuildState
from .index import Embedder, PolicyIndex
from .ingest import FetchReport, fetch_all
from .sources import Source, load_sources

Phase = Callable[[str], None]

MODEL_PHASE = "downloading the embedding model (about 70 MB, first run only)"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def needs_model_download(embedder: Embedder) -> bool:
    """True when the first embedding call will download the model (nothing in its cache folder yet)."""
    cache = getattr(embedder, "cache_dir", None)
    if getattr(embedder, "_model", None) is not None:
        return False
    if cache is None:
        return False  # not a FastEmbedder with a known cache (tests): nothing to download
    cache = Path(cache)
    return not (cache.is_dir() and any(cache.iterdir()))


def ingest_and_index(
    index: PolicyIndex,
    sources: list[Source],
    refresh: bool = False,
    phase: Phase = lambda _p: None,
    fetch: Callable[..., list[FetchReport]] = fetch_all,
    after_fetch: Callable[[list[FetchReport]], None] = lambda _r: None,
) -> tuple[list[FetchReport], dict[str, int]]:
    """Fetch or read `sources`, then rebuild the index from every configured source's snapshot."""
    phase(f"fetching and reading {len(sources)} source(s)")
    reports = fetch(sources, refresh=refresh)
    after_fetch(reports)
    if needs_model_download(getattr(index, "embedder", None)):
        phase(MODEL_PHASE)
        load = getattr(index.embedder, "load", None)
        if load:
            load()
    phase("indexing")
    counts = index.rebuild(load_sources())
    return reports, counts


def summarize(reports: list[FetchReport], counts: dict[str, int]) -> str:
    by = Counter(r.status for r in reports)
    parts = [f"{n} {'read from file' if s == 'read' else s}" for s, n in sorted(by.items())]
    text = f"{sum(counts.values())} passages from {len(counts)} source(s) indexed"
    return f"{text} ({', '.join(parts)})" if parts else text


@dataclass
class IndexBuilder:
    """Runs ingest_and_index in a background thread for the MCP tool. One run at a time."""

    index_path: Path | str
    embedder: Embedder
    on_done: Callable[[], None] = lambda: None  # e.g. make the server's index reload
    fetch: Callable[..., list[FetchReport]] = fetch_all
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _state: IndexBuildState = field(default_factory=lambda: IndexBuildState(status="idle"), init=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)

    def state(self) -> IndexBuildState:
        with self._lock:
            return self._state.model_copy()

    def start(self, refresh: bool = False) -> IndexBuildState:
        """Start a build and return at once; if one is running, report it instead of starting another."""
        with self._lock:
            if self._state.status == "running":
                return self._state.model_copy(update={
                    "message": f"A build is already running (started {self._state.started_at}, "
                               f"now {self._state.phase}). Check list_policy_sources for progress.",
                })
            self._state = IndexBuildState(
                status="running", phase="starting", started_at=_now(), refresh=refresh,
                message="Started. It runs in the background; list_policy_sources shows progress.",
            )
            started = self._state.model_copy()
            self._thread = threading.Thread(target=self._run, args=(refresh,), name="build_policy_index",
                                            daemon=True)
            self._thread.start()
        return started

    def join(self, timeout: float | None = None) -> None:
        """For tests and shutdown: wait for the current run."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _phase(self, text: str) -> None:
        with self._lock:
            self._state = self._state.model_copy(update={"phase": text})

    def _run(self, refresh: bool) -> None:
        # Its own connection: the server's index keeps serving searches from the last committed build.
        index = PolicyIndex(self.index_path, self.embedder)
        try:
            reports, counts = ingest_and_index(index, load_sources(), refresh, self._phase, self.fetch)
            failed = [f"{r.source_id}: {r.detail}" for r in reports if r.status == "failed"]
            unsaved = sum(r.status == "not saved" for r in reports)
            update = {
                "status": "done", "phase": None, "finished_at": _now(),
                "summary": summarize(reports, counts), "failed_sources": failed,
                "not_saved": unsaved, "message": None,
            }
        except Exception as exc:  # noqa: BLE001 - reported through the state, never raised into the server
            with self._lock:
                during = self._state.phase or "starting"
            update = {
                "status": "failed", "finished_at": _now(),
                "message": f"Failed while {during}: {exc.__class__.__name__}: {exc}",
            }
        finally:
            index.db.close()
        with self._lock:
            self._state = self._state.model_copy(update=update)
        if update["status"] == "done":
            try:
                self.on_done()
            except Exception:  # noqa: BLE001 - the build itself succeeded
                traceback.print_exc()
