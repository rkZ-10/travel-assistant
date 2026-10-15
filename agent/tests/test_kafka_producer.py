import json
import logging

import pytest

from travel_agent.config import AgentConfig
from travel_agent.kafka import producer as kp
from travel_agent.kafka.common import KafkaUnavailable, Topics
from travel_agent.kafka.envelope import decode
from travel_agent.kafka.producer import PRODUCER_CONFIG, KafkaEventSink, Publisher, chain, get_publisher
from travel_agent.kafka.scrub import REDACTED, Scrubber
from travel_agent.trace import RunTrace

from .kafka_fakes import FakeProducer


@pytest.fixture(autouse=True)
def _fresh_publishers(monkeypatch):
    monkeypatch.setattr(kp, "_publishers", {})


def sink_with(prod, **kw):
    return KafkaEventSink(Publisher(prod, Topics()), Scrubber(["typed-key-000111"]), **kw)


def sent_envelopes(prod):
    return [(topic, key.decode(), decode(value)) for topic, key, value in prod.sent]


def test_events_and_run_record_share_run_id_and_ordered_seq():
    prod = FakeProducer()
    sink = sink_with(prod, source="eval", case_id="c1", eval_meta={"run": "r", "attempt": 1})
    run_id = sink.start_run()
    sink({"type": "tool_start", "id": "t1", "tool": "search_flights", "label": "x", "input": {}})
    sink({"type": "flight_cards", "cards": []})  # UI display event: not published
    sink({"type": "tool_end", "id": "t1", "tool": "search_flights", "ok": True, "duration_ms": 5, "error": None})
    sink.finish_run(RunTrace(prompt="p", model="m", answer="a"))
    out = sent_envelopes(prod)
    assert [t for t, _, _ in out] == ["agent.events", "agent.events", "agent.runs"]
    assert {k for _, k, _ in out} == {run_id} and [e["seq"] for _, _, e in out] == [1, 2, 3]
    assert out[-1][2]["type"] == "run_finished" and out[-1][2]["payload"]["answer"] == "a"
    assert all(e["source"] == "eval" and e["case_id"] == "c1" and e["eval"]["attempt"] == 1 for _, _, e in out)
    second = sink.start_run()
    sink({"type": "tool_blocked", "id": "t2", "tool": "x", "label": "x", "reason": "r"})
    assert second != run_id and sent_envelopes(prod)[-1][2]["seq"] == 1


def test_scrubs_events_and_run_records():
    prod = FakeProducer()
    sink = sink_with(prod)
    sink({"type": "tool_start", "id": "t1", "tool": "t", "label": "l",
          "input": {"note": "sk-ant-api03-secretsecret", "api_key": "x"}})
    trace = RunTrace(prompt="use typed-key-000111 please", model="m", answer="sk-ant-api03-zzzzzzzzzz")
    sink.finish_run(trace)
    raw = b" ".join(v for _, _, v in prod.sent).decode()
    assert "sk-ant-api03" not in raw and "typed-key-000111" not in raw and raw.count(REDACTED) == 4
    assert trace.prompt == "use typed-key-000111 please"  # the in-memory trace is untouched


def test_fail_open_when_produce_raises(caplog):
    prod = FakeProducer(fail=RuntimeError("broker gone"))
    sink = sink_with(prod)
    with caplog.at_level(logging.WARNING, logger="travel_agent.kafka"):
        for _ in range(5):
            sink({"type": "tool_start", "id": "t", "tool": "t", "label": "l", "input": {}})
        sink.finish_run(RunTrace(prompt="p", model="m"))
    assert sink.publisher.dropped == 6 and prod.sent == []
    assert len([r for r in caplog.records if "produce failed" in r.message]) == 1  # rate-limited


def test_fail_open_when_scrubbing_or_encoding_breaks():
    sink = sink_with(FakeProducer())
    sink({"type": "tool_start", "id": "t", "input": {"x": object()}})  # not JSON-serialisable
    sink.finish_run(object())  # no to_dict
    assert sink.publisher.sent == 0


def test_buffer_is_bounded_and_full_buffer_drops_without_raising():
    prod = FakeProducer(capacity=3, deliver=False)
    sink = sink_with(prod)
    for i in range(10):
        sink({"type": "tool_start", "id": str(i), "tool": "t", "label": "l", "input": {}})
    assert len(prod.queue) == 3 and sink.publisher.dropped == 7
    assert PRODUCER_CONFIG["queue.buffering.max.messages"] <= 10_000
    assert PRODUCER_CONFIG["message.timeout.ms"] <= 10_000
    assert PRODUCER_CONFIG["enable.idempotence"] is True and PRODUCER_CONFIG["acks"] == "all"
    assert prod.polls == 10  # poll(0) after every produce, never a blocking flush
    assert sink.publisher.flush(0.01) == 3 and prod.purged == 3


def test_pinned_run_keeps_id_and_seq_and_only_caller_publishes_run():
    prod = FakeProducer()
    sink = sink_with(prod)
    rid = sink.pin()
    for _attempt in range(2):  # ask_once retry: each attempt's ask() calls start/finish
        assert sink.start_run() == rid
        sink({"type": "tool_start", "id": "t", "tool": "t", "label": "l", "input": {}})
        sink.finish_run(RunTrace(prompt="p", model="m"))
    sink.finish_run(RunTrace(prompt="p", model="m"), force=True)
    out = sent_envelopes(prod)
    assert [e["seq"] for _, _, e in out] == [1, 2, 3] and [t for t, _, _ in out].count("agent.runs") == 1


async def test_chain_calls_existing_sink_first_then_kafka():
    prod, seen = FakeProducer(), []

    async def ws(event):
        seen.append(event["type"])

    sink = sink_with(prod)
    assert chain(ws, None) is ws and chain(None, sink) is sink and chain(None, None) is None
    await chain(ws, sink)({"type": "tool_start", "id": "t", "tool": "t", "label": "l", "input": {}})
    assert seen == ["tool_start"] and len(prod.sent) == 1


def test_get_publisher_off_missing_extra_and_cached(caplog):
    assert get_publisher(AgentConfig()) is None
    cfg = AgentConfig(kafka_bootstrap="127.0.0.1:1")

    def missing(*_):
        raise KafkaUnavailable("the extra is not installed.")

    with caplog.at_level(logging.WARNING, logger="travel_agent.kafka"):
        assert get_publisher(cfg, missing) is None
    assert "Continuing without Kafka" in caplog.text
    assert KafkaEventSink.for_config(cfg) is None  # cached as off; no second warning
    other = AgentConfig(kafka_bootstrap="127.0.0.1:2", kafka_topic_prefix="t.")
    pub = get_publisher(other, lambda *_: FakeProducer())
    assert pub is get_publisher(other) and pub.topics.events == "t.agent.events"


def test_for_config_scrubs_the_key_in_use(monkeypatch):
    monkeypatch.setattr("travel_agent.kafka.scrub.dotenv_values", lambda _p: {})
    cfg = AgentConfig(kafka_bootstrap="x:1", env={"ANTHROPIC_API_KEY": "key-typed-into-ui-42"},
                      run_source="web")
    get_publisher(cfg, lambda *_: FakeProducer())
    sink = KafkaEventSink.for_config(cfg)
    sink.finish_run(RunTrace(prompt="key-typed-into-ui-42", model="m"))
    _, _, value = sink.publisher.producer.sent[0]
    env = json.loads(value)
    assert env["source"] == "web" and env["payload"]["prompt"] == REDACTED
