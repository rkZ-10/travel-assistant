"""`travel-agent events tail`: pretty-print the event stream (demo/debug consumer).

Uses a throwaway consumer group and never commits, so it doesn't disturb the other groups. Reads
agent.events and agent.runs; ordering is per run within a topic, not across the two topics.
"""
from __future__ import annotations

from typing import Any

from ..activity import label
from .envelope import RUN_FINISHED


def format_event(env: dict[str, Any]) -> str:
    p, kind = env["payload"], env["type"]
    tool = str(p.get("tool") or "")
    if kind == "tool_start":
        text = f"-> {label(tool, p.get('input'))}"
    elif kind == "tool_end":
        took = f" {p['duration_ms']} ms" if p.get("duration_ms") is not None else ""
        text = f"{'ok' if p.get('ok') else 'FAILED'} {tool}{took}" + (f": {p['error']}" if p.get("error") else "")
    elif kind == "tool_blocked":
        text = f"BLOCKED {label(tool, p.get('input'))}: {p.get('reason', '')}"
    elif kind == RUN_FINISHED:
        tools = ", ".join(c.get("tool", "?") for c in p.get("tool_calls") or []) or "no tools"
        text = f"== run finished ({tools})" + (f" error: {p['error']}" if p.get("error") else "")
    else:
        text = kind
    case = f" [{env['case_id']}]" if env.get("case_id") else ""
    return f"{env['ts'][11:19]} {env['run_id'][:8]} #{env['seq']:<3} {env['source']:<4}{case} {text}"


class Tail:
    def __init__(self, run_id: str | None = None, out=print) -> None:
        self.run_id, self.out = run_id, out

    def __call__(self, env: dict[str, Any], _msg: Any = None) -> None:
        if self.run_id and not env["run_id"].startswith(self.run_id):
            return
        self.out(format_event(env))
