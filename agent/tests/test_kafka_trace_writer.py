import json

import pytest

from travel_agent.kafka.consumer import ConsumerLoop, Unprocessable
from travel_agent.kafka.envelope import encode, make
from travel_agent.kafka.trace_writer import TraceWriter
from travel_agent.trace import RunTrace, ToolCall

from .kafka_fakes import FakeConsumer, FakeMessage, FakeProducer


def run_env(run_id, answer="6E 243 at ₹4,512.", seq=3):
    t = RunTrace(prompt="HYD to MAA", model="sonnet", answer=answer, started_at="2026-10-16T10:15:00",
                 tool_calls=[ToolCall("t1", "search_flights", {"origin": "HYD"}, False, "p", "full ₹4,512")])
    return make(run_id, seq, "cli", "run_finished", t.to_dict()), t


def messages(envs):
    return [FakeMessage("agent.runs", 0, i, e["run_id"].encode(), encode(e)) for i, e in enumerate(envs)]


def test_writes_same_format_as_save_and_is_idempotent(tmp_path):
    env, trace = run_env("0b9c1f2e-aaaa-4bbb-8ccc-123456789abc")
    out = tmp_path / "kafka_runs"
    # Duplicate delivery plus an unrelated event type.
    other = make("x", 1, "cli", "tool_start", {})
    ConsumerLoop(FakeConsumer(messages([env, other, env])), ["agent.runs"], TraceWriter(out, out=lambda _: None),
                 "trace-writer").run(idle_s=0, poll_s=0)
    files = list(out.glob("*.json"))
    assert [f.name for f in files] == ["0b9c1f2e-aaaa-4bbb-8ccc-123456789abc.json"]
    saved = trace.save(tmp_path / "agent_runs")
    assert files[0].read_bytes() == saved.read_bytes()  # byte-identical to what ask() saves
    assert json.loads(files[0].read_text(encoding="utf-8"))["tool_calls"][0]["result_text"] == "full ₹4,512"


def test_rebuild_from_offset_zero_gives_the_same_files(tmp_path):
    envs = [run_env(f"run-{i}", answer=f"a{i}")[0] for i in range(3)]
    envs.append(run_env("run-1", answer="a1 (newer record for the same key)", seq=9)[0])
    snapshots = []
    for _ in range(2):
        out = tmp_path / f"build{len(snapshots)}"
        ConsumerLoop(FakeConsumer(messages(envs)), ["agent.runs"], TraceWriter(out, out=lambda _: None),
                     "replay").run(idle_s=0, poll_s=0)
        snapshots.append({f.name: f.read_bytes() for f in out.iterdir()})
    assert snapshots[0] == snapshots[1] and len(snapshots[0]) == 3
    assert b"newer record" in snapshots[0]["run-1.json"]


@pytest.mark.parametrize("run_id", ["../evil", "a/b", "..", ""])
def test_unsafe_run_id_is_unprocessable(tmp_path, run_id):
    env, _ = run_env("ok")
    env["run_id"] = run_id
    with pytest.raises(Unprocessable):
        TraceWriter(tmp_path, out=lambda _: None)(env)


def test_bad_payload_goes_to_dlq(tmp_path):
    env = make("run-x", 1, "cli", "run_finished", {"model": "m"})  # no prompt
    dlq = FakeProducer()
    stats = ConsumerLoop(FakeConsumer(messages([env])), ["agent.runs"], TraceWriter(tmp_path, out=lambda _: None),
                         "trace-writer", dlq, "agent.events.dlq").run(idle_s=0, poll_s=0)
    assert stats.dead_lettered == 1 and not list(tmp_path.glob("*.json"))
