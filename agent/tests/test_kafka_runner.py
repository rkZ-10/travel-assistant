"""The runner with a fake SDK client: events reach the existing sink and Kafka, run records are
published once, and Kafka off means no change. The acceptance test runs the real CLI in a
subprocess against a closed port."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from travel_agent import runner
from travel_agent.config import AgentConfig
from travel_agent.evals import runner as eval_runner
from travel_agent.evals.cases import Case
from travel_agent.kafka import producer as kp
from travel_agent.kafka.envelope import decode

from .kafka_fakes import FakeProducer, FakeSDKClient

AGENT_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake_kafka(monkeypatch):
    monkeypatch.setattr(kp, "_publishers", {})
    monkeypatch.setattr(runner, "ClaudeSDKClient", FakeSDKClient)
    monkeypatch.setattr("travel_agent.kafka.scrub.dotenv_values", lambda _p: {})
    prod = FakeProducer()
    real = kp.get_publisher
    monkeypatch.setattr(kp, "get_publisher", lambda cfg, factory=None: real(cfg, lambda *_: prod))
    return prod


def envelopes(prod):
    return [(topic, decode(value)) for topic, _key, value in prod.sent]


async def test_kafka_off_changes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "ClaudeSDKClient", FakeSDKClient)
    seen = []
    agent = runner.TravelAgent(AgentConfig(runs_dir=tmp_path), on_event=seen.append)
    assert agent.kafka is None and agent.hooks.emit == seen.append
    async with agent:
        trace = await agent.ask("HYD to MAA")
    assert trace.answer == "6E 243 at ₹4,512." and [e["type"] for e in seen] == ["tool_start", "tool_end"]


async def test_session_publishes_events_then_run_and_keeps_existing_sink(fake_kafka, tmp_path):
    seen = []

    async def ws(event):  # like web.Session.send
        seen.append(event["type"])

    cfg = AgentConfig(runs_dir=tmp_path, kafka_bootstrap="fake:9092", run_source="web")
    async with runner.TravelAgent(cfg, on_event=ws, ui=True) as agent:
        await agent.ask("first")
        await agent.ask("second")
    assert seen == ["tool_start", "tool_end"] * 2  # the WebSocket path is unchanged
    out = envelopes(fake_kafka)
    assert [(t, e["type"], e["seq"]) for t, e in out] == [
        ("agent.events", "tool_start", 1), ("agent.events", "tool_end", 2), ("agent.runs", "run_finished", 3)] * 2
    first, second = {e["run_id"] for _, e in out[:3]}, {e["run_id"] for _, e in out[3:]}
    assert len(first) == len(second) == 1 and first != second
    assert all(e["source"] == "web" for _, e in out)
    assert out[2][1]["payload"]["tool_calls"][0]["result_text"] == '{"flights": [{"flight": "6E 243", "price_inr": 4512}]}'
    assert len(list(tmp_path.glob("*.json"))) == 2  # traces on disk as before


async def test_ask_once_publishes_one_run_record(fake_kafka, tmp_path):
    cfg = AgentConfig(runs_dir=tmp_path, kafka_bootstrap="fake:9092")
    trace = await runner.ask_once("q", cfg)
    out = envelopes(fake_kafka)
    assert [t for t, _ in out].count("agent.runs") == 1 and out[-1][1]["payload"]["answer"] == trace.answer
    assert [e["seq"] for _, e in out] == [1, 2, 3] and len({e["run_id"] for _, e in out}) == 1


async def test_eval_case_is_tagged_for_the_scorer(fake_kafka, tmp_path):
    case = Case(id="hyd-maa", prompt="HYD to MAA", why="w", tags=["t"], checks={"answer_matches": ["6E 243"], "grounded_amounts": True})
    cfg = AgentConfig(kafka_bootstrap="fake:9092")
    out_dir = tmp_path / "20261016-101500-sonnet"
    result = await eval_runner.run_case(case, cfg, out_dir, attempt=2)
    assert result.passed
    run = [e for t, e in envelopes(fake_kafka) if t == "agent.runs"][0]
    assert run["source"] == "eval" and run["case_id"] == "hyd-maa"
    assert run["eval"] == {"run": "20261016-101500-sonnet", "model": "sonnet", "attempt": 2}


def test_cli_ask_exits_quickly_when_broker_is_unreachable(tmp_path):
    """Acceptance: KAFKA_BOOTSTRAP at a closed port; `travel-agent ask` still answers and exits
    within a few seconds (flush waits at most 2 s, then purges)."""
    pytest.importorskip("confluent_kafka")
    script = ("import sys; from tests.kafka_fakes import patch_for_cli; patch_for_cli(sys.argv[1]); "
              "from travel_agent.cli import main; sys.exit(main(['ask', 'HYD to MAA']))")
    env = {**os.environ, "KAFKA_BOOTSTRAP": "127.0.0.1:1", "PYTHONIOENCODING": "utf-8"}
    started = time.monotonic()
    proc = subprocess.run([sys.executable, "-c", script, str(tmp_path)], cwd=AGENT_DIR, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=30)
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr
    assert "6E 243 at ₹4,512." in proc.stdout
    assert "not delivered" in proc.stderr  # reported, not silent
    assert elapsed < 8, elapsed
    assert len(list(tmp_path.glob("*.json"))) == 1
