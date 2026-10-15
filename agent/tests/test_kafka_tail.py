from travel_agent.kafka.consumer import ConsumerLoop
from travel_agent.kafka.envelope import encode, make
from travel_agent.kafka.tail import Tail, format_event

from .kafka_fakes import FakeConsumer, FakeMessage


def env(seq, type, payload, run_id="0b9c1f2e-aaaa", **kw):
    e = make(run_id, seq, "web", type, payload, **kw)
    e["ts"] = "2026-10-16T10:15:03.120+00:00"
    return e


def test_format_uses_activity_labels():
    start = env(1, "tool_start", {"tool": "search_flights", "input": {"origin": "HYD", "destination": "MAA",
                                                                       "date": "2026-10-20"}})
    assert format_event(start) == "10:15:03 0b9c1f2e #1   web  -> Searching flights HYD → MAA on 2026-10-20"
    end = env(2, "tool_end", {"tool": "search_flights", "ok": False, "duration_ms": 812, "error": "timeout"})
    assert format_event(end).endswith("FAILED search_flights 812 ms: timeout")
    blocked = env(3, "tool_blocked", {"tool": "get_booking_options", "input": {}, "reason": "not allowed"},
                  case_id="c1")
    assert "[c1] BLOCKED Get booking options: not allowed" in format_event(blocked)
    done = env(4, "run_finished", {"tool_calls": [{"tool": "search_flights"}], "error": None})
    assert format_event(done).endswith("== run finished (search_flights)")


def test_tail_filters_by_run_id_prefix_and_never_commits():
    lines = []
    msgs = [FakeMessage("agent.events", 0, i, b"k", encode(env(1, "tool_start", {"tool": "x"}, run_id=rid)))
            for i, rid in enumerate(["abc123", "zzz999", "abc123"])]
    consumer = FakeConsumer(msgs)
    ConsumerLoop(consumer, ["agent.events"], Tail("abc", out=lines.append), "tail-x", commit=False).run(
        idle_s=0, poll_s=0)
    assert len(lines) == 2 and consumer.committed == []
