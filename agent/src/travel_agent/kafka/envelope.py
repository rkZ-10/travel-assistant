"""The message envelope shared by both topics. JSON; new fields must be optional (additive), and
`schema_version` only goes up for a breaking change.

  {schema_version, run_id, seq, ts, source: "cli"|"web"|"eval", case_id?, eval?, type, payload}

`seq` is per run and increases by one per message (tool events, then the run record), so consumers
can drop duplicates on (run_id, seq). `eval` (eval runs only) = {run, started_at, model, attempt}.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = 1
SOURCES = ("cli", "web", "eval")
EVENT_TYPES = ("tool_start", "tool_end", "tool_blocked")  # agent.events
RUN_FINISHED = "run_finished"  # agent.runs; payload is RunTrace.to_dict()


class EnvelopeError(ValueError):
    pass


def make(run_id: str, seq: int, source: str, type: str, payload: dict[str, Any],
         case_id: str | None = None, eval: dict[str, Any] | None = None) -> dict[str, Any]:
    env: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "run_id": run_id, "seq": seq,
                           "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                           "source": source, "type": type, "payload": payload}
    if case_id is not None:
        env["case_id"] = case_id
    if eval is not None:
        env["eval"] = eval
    return env


def encode(env: dict[str, Any]) -> bytes:
    return json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


_REQUIRED = {"schema_version": int, "run_id": str, "seq": int, "ts": str, "source": str, "type": str,
             "payload": dict}


def decode(raw: bytes | None) -> dict[str, Any]:
    """Parse and validate. Unknown fields are kept (additive schema); missing or mistyped required
    fields raise EnvelopeError, which consumers send to the DLQ."""
    if raw is None:
        raise EnvelopeError("empty message")
    try:
        env = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EnvelopeError(f"not JSON: {exc}") from exc
    if not isinstance(env, dict):
        raise EnvelopeError("envelope is not an object")
    for name, typ in _REQUIRED.items():
        if not isinstance(env.get(name), typ) or isinstance(env.get(name), bool):
            raise EnvelopeError(f"missing or invalid field: {name}")
    if env["schema_version"] < 1:
        raise EnvelopeError(f"unsupported schema_version {env['schema_version']}")
    return env
