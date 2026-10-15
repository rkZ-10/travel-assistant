"""quota-tally consumer: counts tool calls per API per calendar month from agent.events and warns as
a month's count nears the budget. Read-only reporting: guard.py and the server's quota guard (stops
at 90 %) stay the enforcement points, and nothing here can block a call.

The counts are an upper bound on API spend: a call the server answers from its cache costs nothing,
and the server's own `get_api_usage` is the authoritative number. Months are UTC calendar months by
event time, which is close to but not exactly each provider's billing cycle.

State is in memory and rebuilt from offset 0 on every start (agent.events keeps 35 days, enough for
a month). Duplicates are dropped on (run_id, seq).
"""
from __future__ import annotations

import os
from collections import defaultdict
from typing import Any

from dotenv import dotenv_values

from ..config import REPO_ROOT

GROUP = "quota-tally"
# Which API each tool spends. get_booking_options also spends SerpApi but the agent can't call it.
API_OF = {"search_flights": "serpapi", "get_flight_status": "airlabs", "get_route_departures": "airlabs"}
# Same defaults and env overrides as the MCP server's config (it isn't imported: MCP boundary).
DEFAULT_BUDGETS = {"serpapi": ("SERPAPI_MONTHLY_BUDGET", 250), "airlabs": ("AIRLABS_MONTHLY_BUDGET", 1000)}
WARN_AT = (0.5, 0.8)  # the server stops at 0.9


def load_budgets() -> dict[str, int]:
    dot = dotenv_values(REPO_ROOT / ".env")
    return {api: int(os.environ.get(var) or dot.get(var) or default)
            for api, (var, default) in DEFAULT_BUDGETS.items()}


class QuotaTally:
    def __init__(self, budgets: dict[str, int] | None = None, out=print) -> None:
        self.budgets = budgets or load_budgets()
        self.out = out
        self.seen: set[tuple[str, int]] = set()
        self.calls: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))  # month -> tool -> n
        self.blocked: dict[str, int] = defaultdict(int)
        self._warned: set[tuple[str, str, float]] = set()

    def api_total(self, month: str, api: str) -> int:
        return sum(n for tool, n in self.calls[month].items() if API_OF.get(tool) == api)

    def __call__(self, env: dict[str, Any], _msg: Any = None) -> None:
        if env["type"] not in ("tool_start", "tool_blocked"):
            return
        key = (env["run_id"], env["seq"])
        if key in self.seen:
            return
        self.seen.add(key)
        month, tool = env["ts"][:7], str(env["payload"].get("tool") or "?")
        if env["type"] == "tool_blocked":
            self.blocked[month] += 1
            return
        self.calls[month][tool] += 1
        api = API_OF.get(tool)
        if api is None:
            return
        total, budget = self.api_total(month, api), self.budgets[api]
        for level in WARN_AT:
            if total >= level * budget and (month, api, level) not in self._warned:
                self._warned.add((month, api, level))
                self.out(f"WARNING {month} {api}: {total}/{budget} calls ({total / budget:.0%}) "
                         "by agent tool calls (cache hits included, so actual API use may be lower)")

    def summary(self) -> str:
        if not self.calls and not self.blocked:
            return "No tool calls recorded."
        lines = []
        for month in sorted(set(self.calls) | set(self.blocked)):
            for api, budget in self.budgets.items():
                total = self.api_total(month, api)
                lines.append(f"{month}  {api:<8} {total:>5}/{budget:<5} ({total / budget:.0%})")
            other = sorted((t, n) for t, n in self.calls[month].items() if t not in API_OF)
            if other:
                lines.append(f"{month}  other    " + ", ".join(f"{t} {n}" for t, n in other))
            if self.blocked[month]:
                lines.append(f"{month}  blocked by the guard: {self.blocked[month]}")
        return "\n".join(lines)
