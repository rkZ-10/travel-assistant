"""build_policy_index: background runs, one at a time, state in list_policy_sources, and only sources.yaml.

No network: the fetcher is a fake, or the real one over an httpx.MockTransport that records every request.
"""
import threading
from urllib.parse import urlsplit

import httpx
import pytest
from mcp import Client

from travel_mcp.rag import build, ingest
from travel_mcp.rag.build import MODEL_PHASE, IndexBuilder
from travel_mcp.rag.index import PolicyIndex
from travel_mcp.rag.ingest import FetchReport
from travel_mcp.rag.sources import load_sources
from travel_mcp.server import build_server

from .conftest import Recorder, make_services
from .rag_helpers import FakeEmbedder
from .test_rag import HTML

WAIT = 10  # seconds; generous, a run here takes milliseconds


class GatedFetch:
    """A fetcher that blocks until released, and records what it was asked to fetch."""

    def __init__(self, fail: Exception | None = None):
        self.calls: list[list[str]] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.fail = fail

    def __call__(self, sources, refresh=False):
        self.calls.append([s.id for s in sources])
        self.entered.set()
        assert self.release.wait(WAIT)
        if self.fail:
            raise self.fail
        return [FetchReport(s.id, "read" if s.file else "fetched", "") for s in sources]


@pytest.fixture
def no_real_http(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("tests must not make a real request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


def builder(tmp_path, fetch, embedder=None):
    return IndexBuilder(tmp_path / "policies.sqlite3", embedder or FakeEmbedder(), fetch=fetch)


def test_runs_in_the_background_and_reports_done(tmp_path, no_real_http):
    fetch = GatedFetch()
    b = builder(tmp_path, fetch)
    assert b.state().status == "idle"
    started = b.start()
    assert started.status == "running" and started.started_at and "background" in started.message
    assert fetch.entered.wait(WAIT)
    assert b.state().status == "running" and b.state().phase.startswith("fetching and reading")
    fetch.release.set()
    b.join(WAIT)
    done = b.state()
    assert done.status == "done" and done.finished_at and done.phase is None
    assert "read from file" in done.summary and "fetched" in done.summary


def test_one_run_at_a_time(tmp_path, no_real_http):
    fetch = GatedFetch()
    b = builder(tmp_path, fetch)
    b.start()
    assert fetch.entered.wait(WAIT)
    second = b.start(refresh=True)
    assert second.status == "running" and "already running" in second.message
    fetch.release.set()
    b.join(WAIT)
    assert len(fetch.calls) == 1 and b.state().refresh is False  # the second call didn't start anything
    fetch.release.clear()
    fetch.entered.clear()
    b.start()  # once finished, a new run may start
    assert fetch.entered.wait(WAIT)
    fetch.release.set()
    b.join(WAIT)
    assert len(fetch.calls) == 2


def test_failure_is_reported_with_its_phase(tmp_path, no_real_http):
    fetch = GatedFetch(fail=OSError("disk full"))
    b = builder(tmp_path, fetch)
    b.start()
    fetch.release.set()
    b.join(WAIT)
    s = b.state()
    assert s.status == "failed" and s.message.startswith("Failed while fetching and reading") and "disk full" in s.message


def test_first_run_reports_the_model_download(tmp_path, no_real_http):
    class SlowFirstModel(FakeEmbedder):
        def __init__(self):
            self.cache_dir = tmp_path / "models"  # empty: the model isn't downloaded yet
            self._model = None
            self.loading = threading.Event()
            self.go = threading.Event()

        def load(self):
            self.loading.set()
            assert self.go.wait(WAIT)
            self._model = object()

    emb = SlowFirstModel()
    fetch = GatedFetch()
    fetch.release.set()
    b = builder(tmp_path, fetch, emb)
    b.start()
    assert emb.loading.wait(WAIT)
    assert b.state().phase == MODEL_PHASE
    emb.go.set()
    b.join(WAIT)
    assert b.state().status == "done"
    assert not build.needs_model_download(emb)  # loaded now


def _server(settings, store, tmp_path, fetch):
    idx = PolicyIndex(tmp_path / "policies.sqlite3", FakeEmbedder())
    svc = make_services(settings, store, Recorder({}), Recorder({}), policies=idx)
    svc.builder = IndexBuilder(idx.path, idx.embedder, on_done=idx.reload, fetch=fetch)
    return build_server(svc), svc


async def test_tool_and_list_policy_sources_report_the_state(settings, store, tmp_path, no_real_http):
    fetch = GatedFetch()
    srv, svc = _server(settings, store, tmp_path, fetch)
    async with Client(srv) as c:
        r = await c.call_tool("list_policy_sources", {})
        assert r.structured_content["index_build"]["status"] == "idle"

        r = await c.call_tool("build_policy_index", {})
        assert not r.is_error and r.structured_content["status"] == "running"
        assert fetch.entered.wait(WAIT)
        r = await c.call_tool("build_policy_index", {"refresh": True})
        assert "already running" in r.structured_content["message"]

        state = (await c.call_tool("list_policy_sources", {})).structured_content["index_build"]
        assert state["status"] == "running" and state["phase"].startswith("fetching")

        fetch.release.set()
        svc.builder.join(WAIT)
        listing = (await c.call_tool("list_policy_sources", {})).structured_content
    assert listing["index_build"]["status"] == "done" and listing["index_build"]["finished_at"]
    assert len(fetch.calls) == 1


async def test_tool_takes_no_url_or_source(settings, store, tmp_path, no_real_http):
    fetch = GatedFetch()
    fetch.release.set()
    srv, svc = _server(settings, store, tmp_path, fetch)
    async with Client(srv) as c:
        tool = [t for t in (await c.list_tools()).tools if t.name == "build_policy_index"][0]
        assert set(tool.input_schema["properties"]) == {"refresh"}
        await c.call_tool("build_policy_index", {"refresh": True, "url": "https://evil.test/", "sources": ["x"]})
        svc.builder.join(WAIT)
    # Whatever extra arguments arrive, the run covers exactly sources.yaml.
    assert fetch.calls == [[s.id for s in load_sources()]]


def test_only_sources_yaml_urls_are_requested(tmp_path, monkeypatch):
    """The real fetcher over a mock transport: every request is a sources.yaml URL or its robots.txt, with
    the honest User-Agent; hand-saved pages are never requested (they're read from disk)."""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html"})

    monkeypatch.setattr(ingest, "make_client", lambda: httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": ingest.UA}, follow_redirects=True))
    b = IndexBuilder(tmp_path / "policies.sqlite3", FakeEmbedder())
    b.start(refresh=True)
    b.join(WAIT)
    assert b.state().status == "done", b.state()

    sources = load_sources()
    fetched = {s.url for s in sources if s.url and not s.file}
    robots = {f"{urlsplit(u).scheme}://{urlsplit(u).netloc}/robots.txt" for u in fetched}
    seen = {str(r.url) for r in requests}
    assert seen and seen <= fetched | robots
    assert fetched <= seen  # each fetchable source was requested once its robots.txt allowed it
    assert not seen & {s.url for s in sources if s.file}  # hand-saved pages: never over the network
    assert all(r.headers["User-Agent"] == ingest.UA and "Mozilla" not in ingest.UA for r in requests)
    assert b.state().not_saved == sum(1 for s in sources if s.file)  # none saved in this temp folder
