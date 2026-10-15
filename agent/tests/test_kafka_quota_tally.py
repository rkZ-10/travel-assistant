from travel_agent.kafka.consumer import ConsumerLoop
from travel_agent.kafka.envelope import encode, make
from travel_agent.kafka.quota_tally import QuotaTally, load_budgets

from .kafka_fakes import FakeConsumer, FakeMessage, FakeProducer


def ev(run_id, seq, tool, ts="2026-10-16T10:00:00.000+00:00", type="tool_start"):
    e = make(run_id, seq, "cli", type, {"tool": tool, "input": {}})
    e["ts"] = ts
    return e


def test_counts_per_api_and_month_dedupes_and_warns():
    lines = []
    tally = QuotaTally({"serpapi": 4, "airlabs": 10}, out=lines.append)
    events = [ev("r1", 1, "search_flights"), ev("r1", 1, "search_flights"),  # duplicate delivery
              ev("r1", 3, "search_flights"), ev("r2", 1, "get_flight_status"),
              ev("r2", 2, "search_policies"), ev("r2", 3, "search_flights", type="tool_end"),
              ev("r3", 1, "search_flights", type="tool_blocked"),
              ev("r4", 1, "search_flights"), ev("r4", 2, "search_flights"),
              ev("r5", 1, "search_flights", ts="2026-11-01T00:00:01.000+00:00")]
    for e in events:
        tally(e)
    assert tally.api_total("2026-10", "serpapi") == 4 and tally.api_total("2026-10", "airlabs") == 1
    assert tally.api_total("2026-11", "serpapi") == 1
    warnings = [line for line in lines if "serpapi" in line]
    assert len(warnings) == 2 and "2/4" in warnings[0] and "4/4" in warnings[1]  # 50 % then 80 %, once each
    s = tally.summary()
    assert "2026-10  serpapi      4/4" in s and "search_policies 1" in s and "blocked by the guard: 1" in s


def test_rebuild_from_offset_zero_and_malformed_to_dlq():
    msgs = [FakeMessage("agent.events", 0, i, b"r", encode(ev("r", i + 1, "search_flights"))) for i in range(3)]
    msgs.append(FakeMessage("agent.events", 0, 3, b"r", b'{"type": "tool_start"}'))
    dlq = FakeProducer()
    tally = QuotaTally({"serpapi": 250, "airlabs": 1000}, out=lambda _: None)
    stats = ConsumerLoop(FakeConsumer(msgs), ["agent.events"], tally, "quota-tally", dlq, "agent.events.dlq",
                         from_beginning=True).run(idle_s=0, poll_s=0)
    assert tally.api_total("2026-10", "serpapi") == 3 and stats.dead_lettered == 1


def test_budgets_follow_server_env_overrides(monkeypatch):
    monkeypatch.setattr("travel_agent.kafka.quota_tally.dotenv_values", lambda _p: {"AIRLABS_MONTHLY_BUDGET": "500"})
    monkeypatch.delenv("SERPAPI_MONTHLY_BUDGET", raising=False)
    monkeypatch.delenv("AIRLABS_MONTHLY_BUDGET", raising=False)
    assert load_budgets() == {"serpapi": 250, "airlabs": 500}
