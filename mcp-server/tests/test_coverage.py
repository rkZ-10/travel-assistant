"""search_policies says which airlines are indexed instead of answering with another airline's rules."""
from mcp import Client

from travel_mcp.rag.coverage import airlines_in_query, coverage
from travel_mcp.rag.index import PolicyIndex
from travel_mcp.rag.sources import Source
from travel_mcp.server import build_server

from .conftest import Recorder, make_services
from .rag_helpers import AKASA_MD, DGCA_MD, SOURCES, FakeEmbedder, write_snapshot


def test_airlines_in_query():
    assert airlines_in_query("Air India Express baggage vs IndiGo") == ["IX", "6E"]
    assert airlines_in_query("air india smart fares") == ["AI"]
    assert airlines_in_query("AI 2981 cancelled, and 6E?") == ["AI", "6E"]
    assert airlines_in_query("Spice Jet and Fly91 and Star Air") == ["SG", "IC", "S5"]
    assert airlines_in_query("said aisle fair cancellation") == []  # 'ai' inside words isn't Air India
    assert airlines_in_query("checked baggage allowance") == []


def test_coverage_message_says_how_to_add(tmp_path):
    srcs = [
        Source(id="m", airline="6E", title="x", url="https://a.test/p", file="manual/none.html"),
        Source(id="q", airline="QP", title="y", url="https://b.test/q"),
    ]
    cov = coverage(["6E", "QP", "S5"], {"QP", "DGCA"}, srcs)
    assert cov.not_indexed == ["6E", "S5"]
    assert "IndiGo (6E)" in cov.message and "save https://a.test/p from a browser" in cov.message
    assert "Star Air (S5): no policy sources are configured" in cov.message
    assert "weren't checked" in cov.message
    assert coverage(["QP"], {"QP"}, srcs).message is None


def _server(settings, store, tmp_path):
    write_snapshot(tmp_path, SOURCES[1], AKASA_MD)  # QP
    write_snapshot(tmp_path, SOURCES[2], DGCA_MD)  # DGCA; no IndiGo snapshot
    idx = PolicyIndex(":memory:", FakeEmbedder())
    idx.rebuild(SOURCES, tmp_path)
    return build_server(make_services(settings, store, Recorder({}), Recorder({}), policies=idx))


async def call(srv, args):
    async with Client(srv) as c:
        r = await c.call_tool("search_policies", args)
    assert not r.is_error, r.content
    return r.structured_content


async def test_missing_airline_by_argument(settings, store, tmp_path):
    out = await call(_server(settings, store, tmp_path), {"query": "checked baggage allowance", "airlines": ["6e"]})
    cov = out["coverage"]
    assert cov["requested"] == ["6E"] and cov["not_indexed"] == ["6E"]
    assert cov["indexed_airlines"] == ["DGCA", "QP"]
    assert "IndiGo (6E)" in cov["message"]
    assert {p["airline"] for p in out["passages"]} <= {"DGCA"}  # never Akasa's baggage rules


async def test_missing_airline_named_in_query(settings, store, tmp_path):
    out = await call(_server(settings, store, tmp_path), {"query": "IndiGo checked baggage allowance"})
    cov = out["coverage"]
    assert cov["requested_from_query"] is True and cov["not_indexed"] == ["6E"]
    assert {p["airline"] for p in out["passages"]} <= {"DGCA"}


async def test_missing_airline_without_regulations_returns_nothing(settings, store, tmp_path):
    out = await call(
        _server(settings, store, tmp_path),
        {"query": "baggage", "airlines": ["6E"], "include_regulations": False},
    )
    assert out["passages"] == [] and out["coverage"]["message"]


async def test_covered_airline_has_no_message(settings, store, tmp_path):
    out = await call(_server(settings, store, tmp_path), {"query": "Akasa checked baggage allowance"})
    assert out["coverage"]["message"] is None and out["coverage"]["not_indexed"] == []
    assert out["passages"][0]["airline"] == "QP" and "15 kg" in out["passages"][0]["text"]


async def test_mixed_request_searches_the_covered_airline_and_flags_the_other(settings, store, tmp_path):
    out = await call(_server(settings, store, tmp_path), {"query": "baggage", "airlines": ["QP", "6E"]})
    assert out["coverage"]["not_indexed"] == ["6E"]
    assert {p["airline"] for p in out["passages"]} <= {"QP", "DGCA"}
    assert any(p["airline"] == "QP" for p in out["passages"])


async def test_general_question_has_no_requested_airlines(settings, store, tmp_path):
    out = await call(_server(settings, store, tmp_path), {"query": "denied boarding compensation"})
    assert out["coverage"]["requested"] == [] and out["coverage"]["message"] is None
    assert out["passages"]


async def test_list_policy_sources_shows_indexed(settings, store, tmp_path):
    srv = _server(settings, store, tmp_path)
    async with Client(srv) as c:
        r = await c.call_tool("list_policy_sources", {})
    rows = r.structured_content["sources"]
    assert r.structured_content["index_build"]["status"] == "idle"
    assert rows and all(row["indexed"] is False for row in rows)  # the real sources.yaml ids aren't in this test index
    assert all(row["how_to_add"] for row in rows)
