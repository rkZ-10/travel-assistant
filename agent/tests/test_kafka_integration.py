"""Against a real broker (docker-compose.kafka.yml). Skipped unless KAFKA_BOOTSTRAP is set:

    docker compose -f docker-compose.kafka.yml up -d
    $env:KAFKA_BOOTSTRAP="127.0.0.1:9092"; python -m uv run pytest -m kafka

Each session uses its own topic prefix and deletes those topics afterwards. The agent is the fake SDK
client, so no model or API quota is used.
"""
import json
import os
import uuid

import pytest

pytestmark = [pytest.mark.kafka,
              pytest.mark.skipif(not os.environ.get("KAFKA_BOOTSTRAP"), reason="needs KAFKA_BOOTSTRAP")]
ck = pytest.importorskip("confluent_kafka")

from travel_agent import runner  # noqa: E402
from travel_agent.config import AgentConfig  # noqa: E402
from travel_agent.evals import runner as eval_runner  # noqa: E402
from travel_agent.evals.cases import Case, Checks  # noqa: E402
from travel_agent.kafka import admin as kadmin  # noqa: E402
from travel_agent.kafka import producer as kp  # noqa: E402
from travel_agent.kafka.common import Topics  # noqa: E402
from travel_agent.kafka.consumer import ConsumerLoop, make_consumer, make_dlq_producer  # noqa: E402
from travel_agent.kafka.eval_scorer import replay  # noqa: E402
from travel_agent.kafka.quota_tally import QuotaTally  # noqa: E402
from travel_agent.kafka.tail import Tail  # noqa: E402
from travel_agent.kafka.trace_writer import TraceWriter  # noqa: E402

from .kafka_fakes import FakeSDKClient  # noqa: E402

BOOT = os.environ.get("KAFKA_BOOTSTRAP", "")
IDLE = 4.0
CASE = Case(id="it-search", prompt="HYD to MAA", checks=Checks(tools_include=["search_flights"], grounded_amounts=True))


@pytest.fixture(scope="module")
def topics():
    t = Topics(f"it-{uuid.uuid4().hex[:8]}.")
    admin = kadmin.admin_client(BOOT)
    assert {s for _, s in kadmin.init_topics(admin, t)} == {"created"}
    yield t
    for fut in admin.delete_topics([t.events, t.runs, t.dlq], operation_timeout=10).values():
        fut.result()


@pytest.fixture
def cfg(topics, tmp_path, monkeypatch):
    monkeypatch.setattr(kp, "_publishers", {})
    monkeypatch.setattr(runner, "ClaudeSDKClient", FakeSDKClient)
    return AgentConfig(runs_dir=tmp_path / "agent_runs", kafka_bootstrap=BOOT, kafka_topic_prefix=topics.prefix)


async def produce_runs(cfg, n=1, eval_run=None):
    for i in range(n):
        if eval_run:
            await eval_runner.run_case(CASE, cfg, eval_run, attempt=i + 1)
        else:
            await runner.ask_once(f"run {i}", cfg)
    assert kp.flush_publishers(10) == 0


def consume(topics_to_read, handler, group, topics, **kw):
    loop = ConsumerLoop(make_consumer(BOOT, group), topics_to_read, handler, group, make_dlq_producer(BOOT),
                        topics.dlq, from_beginning=kw.pop("from_beginning", False))
    loop.run(idle_s=kw.pop("idle_s", IDLE), **kw)
    return loop.stats


def group():
    return f"it-{uuid.uuid4().hex[:8]}"


async def test_one_run_reaches_all_four_consumers(cfg, topics, tmp_path):
    await produce_runs(cfg, eval_run=tmp_path / "evals" / "20261016-101500-sonnet")
    # trace-writer: same bytes as the trace ask_once saved itself
    out = tmp_path / "kafka_runs"
    consume([topics.runs], TraceWriter(out, out=lambda _: None), group(), topics)
    [written] = list(out.glob("*.json"))
    [saved] = list((tmp_path / "evals").rglob("traces/*/*.json"))
    assert written.read_bytes() == saved.read_bytes()
    # eval-scorer replay
    lines = []
    code = replay(cfg, [CASE], idle_s=IDLE, results_dir=tmp_path / "results", out=lines.append)
    assert code == 0 and any("it-search#1: PASS" in line for line in lines)
    # quota-tally
    tally = QuotaTally({"serpapi": 250, "airlabs": 1000}, out=lambda _: None)
    consume([topics.events], tally, group(), topics, from_beginning=True)
    assert sum(tally.api_total(m, "serpapi") for m in list(tally.calls)) == 1
    # tail
    tail_lines = []
    loop = ConsumerLoop(make_consumer(BOOT, group()), [topics.events, topics.runs], Tail(out=tail_lines.append),
                        "tail", commit=False)
    loop.run(idle_s=IDLE)
    assert any("Searching flights HYD → MAA" in line for line in tail_lines)
    assert any("run finished" in line and "[it-search]" in line for line in tail_lines)


async def test_restarted_consumer_resumes_from_committed_offset(cfg, topics, tmp_path):
    await produce_runs(cfg, n=3)
    g, out = group(), tmp_path / "w"
    first = TraceWriter(out, out=lambda _: None)
    stats = consume([topics.runs], first, g, topics, should_stop=lambda: len(list(out.glob("*.json"))) >= 1)
    assert stats.handled >= 1
    done_before = {f.name for f in out.glob("*.json")}
    seen = []
    second = TraceWriter(out, out=seen.append)
    consume([topics.runs], second, g, topics)
    total = {f.name for f in out.glob("*.json")}
    # The restarted consumer skips what was committed and picks up the rest of this test's runs.
    assert not {line.split()[1] for line in seen} & done_before
    admin, reader = kadmin.admin_client(BOOT), make_consumer(BOOT, "ops")
    marks = kadmin.watermarks(reader, kadmin.topic_partitions(admin, [topics.runs]))
    reader.close()
    rows = kadmin.lag_rows({g: kadmin.committed_offsets(admin, g)}, marks)
    assert rows and all(lag == 0 for *_, lag in rows)
    assert len(total) >= 3


async def test_uncommitted_message_is_redelivered_after_a_crash(cfg, topics, tmp_path):
    await produce_runs(cfg, n=1)
    g = group()

    def crash(env, _msg):
        if env["type"] == "run_finished":
            raise OSError("simulated crash before commit")

    with pytest.raises(OSError):
        consume([topics.runs], crash, g, topics, from_beginning=True)
    stats = consume([topics.runs], TraceWriter(tmp_path / "w", out=lambda _: None), g, topics)
    assert stats.handled >= 1  # at-least-once: handled again after the restart


async def test_replay_from_offset_zero_gives_the_same_output(cfg, topics, tmp_path):
    await produce_runs(cfg, n=2)
    builds = []
    for i in range(2):
        out = tmp_path / f"build{i}"
        consume([topics.runs], TraceWriter(out, out=lambda _: None), group(), topics, from_beginning=True)
        builds.append({f.name: f.read_bytes() for f in out.iterdir()})
    assert builds[0] == builds[1] and len(builds[0]) >= 2


def test_malformed_event_goes_to_dlq_and_dlq_command_shows_it(topics):
    p = ck.Producer({"bootstrap.servers": BOOT})
    p.produce(topics.events, key=b"bad", value=b"{this is not json")
    assert p.flush(10) == 0
    stats = consume([topics.events], QuotaTally({"serpapi": 1, "airlabs": 1}, out=lambda _: None), group(),
                    topics, from_beginning=True)
    assert stats.dead_lettered >= 1
    reader = make_consumer(BOOT, "ops")
    marks = kadmin.watermarks(reader, kadmin.topic_partitions(kadmin.admin_client(BOOT), [topics.dlq]))
    msgs = kadmin.recent_dead_letters(reader, marks, 5)
    reader.close()
    text = "\n".join(kadmin.format_dead_letter(m) for m in msgs)
    assert "{this is not json" in text and f"from {topics.events}" in text and "EnvelopeError" in text


def test_events_carry_no_typed_key(topics, tmp_path, monkeypatch):
    monkeypatch.setattr(kp, "_publishers", {})
    monkeypatch.setattr(runner, "ClaudeSDKClient", FakeSDKClient)
    key = "sk-ant-api03-" + "x" * 40
    cfg = AgentConfig(runs_dir=tmp_path, kafka_bootstrap=BOOT, kafka_topic_prefix=topics.prefix,
                      env={"ANTHROPIC_API_KEY": key}, run_source="web")
    import asyncio

    asyncio.run(runner.ask_once(f"my key is {key}", cfg))
    assert kp.flush_publishers(10) == 0
    raw = []
    loop = ConsumerLoop(make_consumer(BOOT, group()), [topics.events, topics.runs],
                        lambda env, msg: raw.append(msg.value()), "raw", commit=False)
    loop.run(idle_s=IDLE)
    assert raw and not any(key.encode() in r or b"sk-ant-api03" in r for r in raw)
    assert any(json.loads(r).get("source") == "web" for r in raw)
