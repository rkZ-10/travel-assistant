import json
from dataclasses import asdict

from travel_agent.config import AgentConfig
from travel_agent.evals.cases import Case, Checks
from travel_agent.evals.runner import rescore
from travel_agent.kafka.envelope import encode, make
from travel_agent.kafka.eval_scorer import SUFFIX, EvalScorer, replay
from travel_agent.trace import RunTrace, ToolCall

from .kafka_fakes import FakeConsumer, FakeMessage, FakeProducer

FLIGHTS = '{"itineraries":[{"price":6839,"segments":[{"flight_number":"IX 1831"}]}]}'
CASES = [
    Case(id="cheapest", prompt="HYD to MAA", checks=Checks(tools_include=["search_flights"], grounded_amounts=True)),
    Case(id="asks-date", prompt="fly to Goa", checks=Checks(asks_question=True)),
]
RUN = "20261016-101500-sonnet"


def eval_trace(answer, calls=()):
    t = RunTrace(prompt="p", model="sonnet", answer=answer, started_at="2026-10-16T10:15:03")
    t.tool_calls = [ToolCall(f"t{i}", tool, {}, False, "", out) for i, (tool, out) in enumerate(calls)]
    return t


def run_env(run_id, case_id, trace, attempt=1, source="eval"):
    return make(run_id, 3, source, "run_finished", trace.to_dict(), case_id=case_id,
                eval={"run": RUN, "model": "sonnet", "attempt": attempt})


TRACES = {
    "cheapest": eval_trace("IX 1831 at ₹6,839.", [("search_flights", FLIGHTS)]),
    "asks-date": eval_trace("Goa it is: ₹9,999 one way."),  # no question, ungrounded: fails
}


def records():
    envs = [run_env("r-cheap", "cheapest", TRACES["cheapest"]),
            run_env("r-goa", "asks-date", TRACES["asks-date"]),
            run_env("r-cheap", "cheapest", TRACES["cheapest"]),  # duplicate delivery
            run_env("r-cli", None, eval_trace("x"), source="cli"),  # not an eval run
            run_env("r-old", "removed-case", eval_trace("x"))]  # case no longer in cases.yaml
    return [FakeMessage("agent.runs", 0, i, e["run_id"].encode(), encode(e)) for i, e in enumerate(envs)]


def test_scores_like_rescore_of_the_saved_run(tmp_path):
    # The same run as run_eval would have saved it.
    disk = tmp_path / "disk" / RUN
    for case_id, t in TRACES.items():
        t.save(disk / "traces" / f"{case_id}-1")
    (disk / "results.json").write_text(json.dumps({"started_at": "20261016-101500", "model": "sonnet"}))
    expected = rescore(disk, CASES)

    lines = []
    replay(AgentConfig(), CASES, consumer=FakeConsumer(records()), dlq_producer=FakeProducer(), idle_s=0,
           results_dir=tmp_path / "results", out=lines.append)
    out_dir = next((tmp_path / "results").glob("kafka-*")) / RUN
    got = json.loads((out_dir / f"results{SUFFIX}.json").read_text(encoding="utf-8"))
    assert got["results"] == [asdict(r) for r in expected.results]
    assert [r["passed"] for r in got["results"]] == [True, False]
    assert (out_dir / f"summary{SUFFIX}.md").read_text(encoding="utf-8").startswith("# Eval run 20261016-101500-rescored")
    assert any("removed-case" in line for line in lines)
    assert len(list((out_dir / "traces" / "cheapest-1").iterdir())) == 1  # duplicate overwrote


def test_replay_exit_code_and_empty_topic(tmp_path):
    passing = [m for m in records() if b'"cheapest"' in m.value()]
    assert replay(AgentConfig(), CASES, consumer=FakeConsumer(passing), dlq_producer=FakeProducer(),
                  idle_s=0, results_dir=tmp_path, out=lambda _: None) == 0
    assert replay(AgentConfig(), CASES, consumer=FakeConsumer(records()), dlq_producer=FakeProducer(),
                  idle_s=0, results_dir=tmp_path, out=lambda _: None) == 1
    assert replay(AgentConfig(), CASES, consumer=FakeConsumer([]), dlq_producer=FakeProducer(),
                  idle_s=0, results_dir=tmp_path, out=lambda _: None) == 1


def test_restarted_consumer_still_reports_the_whole_run(tmp_path):
    msgs = records()
    EvalScorer(tmp_path, CASES, out=lambda _: None)(json.loads(msgs[0].value()))
    second = EvalScorer(tmp_path, CASES, out=lambda _: None)  # new process, later offsets only
    second(json.loads(msgs[1].value()))
    assert [r.case_id for r in second.runs[tmp_path / RUN].results] == ["cheapest", "asks-date"]


def test_from_kafka_needs_bootstrap(monkeypatch, capsys):
    from travel_agent.evals import cli

    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    monkeypatch.setattr("travel_agent.config.dotenv_values", lambda _p: {})
    assert cli.main(["--from-kafka"]) == 2 and "KAFKA_BOOTSTRAP" in capsys.readouterr().out
