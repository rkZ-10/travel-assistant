"""eval-scorer consumer: agent.runs (source=eval) -> the same scored report as `travel-eval --rescore`.

No check logic lives here. Each eval run record is written into the directory layout `run_case`
produces (`<run>/results.json` + `traces/<case>-<attempt>/<run_id>.json`), then that directory is
scored with `evals.runner.rescore` and written with `evals.report.write`. Overwrite-by-path makes it
idempotent, and because the files persist, a restarted consumer still reports the whole run.

Replay re-scores *recorded* behaviour (e.g. after fixing a check). It doesn't test a changed prompt
or guard: the agent would act differently, so that needs a new eval run.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import REPO_ROOT, AgentConfig
from ..evals.cases import Case
from ..evals.report import markdown, write
from ..evals.runner import RESULTS_DIR, EvalRun, rescore
from .common import Topics
from .consumer import ConsumerLoop, Unprocessable, make_consumer, make_dlq_producer
from .envelope import RUN_FINISHED
from .trace_writer import parse_trace, safe_id, write_atomic

DEFAULT_DIR = REPO_ROOT / ".data" / "kafka_scores"
GROUP = "eval-scorer"
SUFFIX = "-from-kafka"
STAMP = re.compile(r"^\d{8}-\d{6}")


class EvalScorer:
    def __init__(self, out_root: Path, cases: list[Case], out=print) -> None:
        self.out_root, self.cases, self.out = Path(out_root), cases, out
        self.by_id = {c.id: c for c in cases}
        self.runs: dict[Path, EvalRun] = {}

    def __call__(self, env: dict[str, Any], _msg: Any = None) -> None:
        if env["type"] != RUN_FINISHED or env.get("source") != "eval":
            return
        case_id = env.get("case_id")
        if case_id not in self.by_id:
            self.out(f"skip run {env['run_id']}: case {case_id!r} isn't in evals/cases.yaml")
            return
        trace = parse_trace(env)
        meta = env.get("eval") or {}
        attempt = meta.get("attempt", 1)
        if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
            raise Unprocessable(f"bad eval attempt: {attempt!r}")
        model = str(meta.get("model") or trace.model)
        stamp = datetime.fromisoformat(trace.started_at).strftime("%Y%m%d-%H%M%S")
        run_name = safe_id(meta.get("run") or f"{stamp}-{model}", "eval run")
        run_dir = self.out_root / run_name
        if not (run_dir / "results.json").exists():
            started = m.group(0) if (m := STAMP.match(run_name)) else stamp
            write_atomic(run_dir / "results.json",
                         json.dumps({"started_at": started, "model": model, "results": []}, indent=2))
        case_dir = run_dir / "traces" / f"{safe_id(case_id, 'case_id')}-{attempt}"
        write_atomic(case_dir / f"{safe_id(env['run_id'])}.json", trace.to_json())
        run = self.report(run_dir)
        r = next(x for x in run.results if x.case_id == case_id and x.attempt == attempt)
        self.out(f"{run_name} {case_id}#{attempt}: {'PASS' if r.passed else 'FAIL'}"
                 + ("" if r.passed else "  " + "; ".join(c.name for c in r.failed)))

    def report(self, run_dir: Path) -> EvalRun:
        run = rescore(run_dir, self.cases)
        write(run, suffix=SUFFIX)
        self.runs[run_dir] = run
        return run


def replay(cfg: AgentConfig, cases: list[Case], group: str | None = None, idle_s: float = 10.0,
           consumer: Any = None, dlq_producer: Any = None, results_dir: Path = RESULTS_DIR, out=print) -> int:
    """`travel-eval --from-kafka`: re-score every eval run in agent.runs from offset 0 into a fresh
    output directory. No agent calls."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_root = results_dir / f"kafka-{stamp}"
    group = group or f"{GROUP}-replay-{stamp}"
    topics = Topics(cfg.kafka_topic_prefix)
    if consumer is None:
        consumer, dlq_producer = make_consumer(cfg.kafka_bootstrap, group), make_dlq_producer(cfg.kafka_bootstrap)
    scorer = EvalScorer(out_root, cases, out=out)
    out(f"Re-scoring eval runs from {topics.runs} (group {group}, from offset 0) into {out_root}")
    loop = ConsumerLoop(consumer, [topics.runs], scorer, group, dlq_producer, topics.dlq, from_beginning=True)
    loop.run(idle_s=idle_s)
    if not scorer.runs:
        out("No eval runs found in the topic.")
        return 1
    for run_dir, run in sorted(scorer.runs.items()):
        out("\n" + markdown(run))
        out(f"Report: {run_dir / f'summary{SUFFIX}.md'}")
    return 0 if all(r.passed for run in scorer.runs.values() for r in run.results) else 1
