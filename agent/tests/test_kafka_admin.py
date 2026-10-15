"""Topic setup without a broker: a fake AdminClient and NewTopic."""
from concurrent.futures import Future

import pytest

from travel_agent.kafka.admin import init_topics
from travel_agent.kafka.common import KafkaUnavailable, Topics, load_client


class _Err:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class FakeAdmin:
    def __init__(self, existing=()):
        self.existing = set(existing)
        self.created = []

    def create_topics(self, specs, request_timeout):
        out = {}
        for spec in specs:
            fut = Future()
            if spec["name"] in self.existing:
                fut.set_exception(Exception(_Err("TOPIC_ALREADY_EXISTS")))
            else:
                self.existing.add(spec["name"])
                self.created.append(spec)
                fut.set_result(None)
            out[spec["name"]] = fut
        return out


def new_topic(name, **kw):
    return {"name": name, **kw}


def test_init_creates_then_is_idempotent():
    admin = FakeAdmin()
    first = init_topics(admin, Topics("dev."), new_topic)
    assert first == [("dev.agent.events", "created"), ("dev.agent.runs", "created"),
                     ("dev.agent.events.dlq", "created")]
    by_name = {s["name"]: s for s in admin.created}
    assert by_name["dev.agent.events"]["num_partitions"] == 3
    assert by_name["dev.agent.events"]["config"]["retention.ms"] == str(35 * 24 * 3600 * 1000)
    assert by_name["dev.agent.runs"]["config"]["cleanup.policy"] == "compact"
    assert all(s["replication_factor"] == 1 for s in admin.created)
    assert {status for _, status in init_topics(admin, Topics("dev."), new_topic)} == {"exists"}


def test_init_raises_other_errors():
    class Broken(FakeAdmin):
        def create_topics(self, specs, request_timeout):
            fut = Future()
            fut.set_exception(Exception(_Err("CLUSTER_AUTHORIZATION_FAILED")))
            return {"x": fut}

    with pytest.raises(Exception):
        init_topics(Broken(), Topics(), new_topic)


def test_kafka_command_without_bootstrap_is_a_clear_error(monkeypatch, capsys):
    from travel_agent import cli

    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    monkeypatch.setattr("travel_agent.config.dotenv_values", lambda _p: {})
    assert cli.main(["kafka", "init"]) == 2
    assert "KAFKA_BOOTSTRAP" in capsys.readouterr().out


def test_load_client_message_when_extra_missing(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_kafka(name, *a, **kw):
        if name == "confluent_kafka":
            raise ImportError(name)
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_kafka)
    with pytest.raises(KafkaUnavailable, match="--extra kafka"):
        load_client()


def test_lag_rows_and_formatting():
    from travel_agent.kafka.admin import format_dead_letter, format_lag, format_status, lag_rows

    from .kafka_fakes import FakeMessage

    marks = {("agent.runs", 0): (0, 5), ("agent.runs", 1): (2, 4), ("agent.events", 0): (0, 9)}
    rows = lag_rows({"trace-writer": {("agent.runs", 0): 5}, "idle": {}}, marks)
    assert rows == [("trace-writer", "agent.runs", 0, 5, 5, 0), ("trace-writer", "agent.runs", 1, None, 4, 2)]
    assert "trace-writer" in format_lag(rows) and "committed offsets" in format_lag([])
    assert "agent.events.dlq             missing" in format_status(marks, ["agent.events.dlq"])
    msg = FakeMessage("agent.events.dlq", 0, 7, b"k", b"{bad", headers=[
        ("error", b"EnvelopeError: not JSON"), ("source.topic", b"agent.events"),
        ("source.partition", b"2"), ("source.offset", b"41"), ("consumer.group", b"quota-tally")])
    assert format_dead_letter(msg).splitlines() == [
        "[0@7] from agent.events[2]@41 group=quota-tally", "  error: EnvelopeError: not JSON", "  value: {bad"]
