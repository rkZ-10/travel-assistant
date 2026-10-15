import pytest

from travel_agent.kafka.consumer import OFFSET_BEGINNING, ConsumerLoop, DLQUnavailable, Unprocessable
from travel_agent.kafka.envelope import encode, make

from .kafka_fakes import FakeConsumer, FakeMessage, FakeProducer


def msg(offset, env=None, raw=None, topic="agent.events", partition=0):
    value = raw if raw is not None else encode(env)
    key = env["run_id"].encode() if env else b"r"
    return FakeMessage(topic, partition, offset, key, value)


def ev(seq, type="tool_start", run_id="r1"):
    return make(run_id, seq, "cli", type, {"tool": "search_flights", "input": {}})


def loop_for(messages, handler, dlq=None, **kw):
    consumer = FakeConsumer(messages)
    loop = ConsumerLoop(consumer, ["agent.events"], handler, "g1", dlq_producer=dlq,
                        dlq_topic="agent.events.dlq" if dlq else None, **kw)
    return loop, consumer


def test_commits_after_each_handled_message():
    seen = []
    loop, consumer = loop_for([msg(0, ev(1)), msg(1, ev(2))], lambda env, _m: seen.append(env["seq"]))
    stats = loop.run(idle_s=0, poll_s=0)
    assert seen == [1, 2] and stats.handled == 2
    assert consumer.committed == [("agent.events", 0, 1), ("agent.events", 0, 2)] and consumer.closed


def test_malformed_and_unprocessable_go_to_dlq_with_source_headers():
    dlq = FakeProducer()

    def handler(env, _m):
        if env["seq"] == 2:
            raise Unprocessable("payload has no tool_calls")

    loop, consumer = loop_for([msg(0, raw=b"{not json"), msg(1, ev(2)), msg(2, ev(3))], handler, dlq)
    stats = loop.run(idle_s=0, poll_s=0)
    assert stats.handled == 1 and stats.dead_lettered == 2
    assert [c[2] for c in consumer.committed] == [1, 2, 3]  # dead letters are committed too
    topic, key, value, headers = dlq.sent[0]
    h = dict(headers)
    assert topic == "agent.events.dlq" and value == b"{not json"
    assert h["source.topic"] == b"agent.events" and h["source.offset"] == b"0" and h["consumer.group"] == b"g1"
    assert h["error"].startswith(b"EnvelopeError")
    assert dict(dlq.sent[1][3])["error"] == b"Unprocessable: payload has no tool_calls"


def test_other_errors_stop_without_commit_so_the_message_is_redelivered():
    def handler(env, _m):
        raise OSError("disk full")

    loop, consumer = loop_for([msg(0, ev(1))], handler, FakeProducer())
    with pytest.raises(OSError):
        loop.run(idle_s=0, poll_s=0)
    assert consumer.committed == [] and consumer.closed


def test_dlq_write_failure_stops_without_commit():
    loop, consumer = loop_for([msg(0, raw=b"x")], lambda *_: None, FakeProducer(deliver=False))
    with pytest.raises(DLQUnavailable):
        loop.run(idle_s=0, poll_s=0)
    assert consumer.committed == []


def test_from_beginning_rewinds_each_partition_once():
    class P:
        def __init__(self, topic, partition):
            self.topic, self.partition, self.offset = topic, partition, 42

    loop, consumer = loop_for([], lambda *_: None, from_beginning=True)
    parts = [P("agent.events", 0), P("agent.events", 1)]
    loop._on_assign(consumer, parts)
    assert [p.offset for p in parts] == [OFFSET_BEGINNING] * 2 and consumer.assigned == parts
    again = [P("agent.events", 0)]
    loop._on_assign(consumer, again)  # a later rebalance doesn't rewind again
    assert again[0].offset == 42
