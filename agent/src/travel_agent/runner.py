"""Build the agent and run it, one-shot (`ask`) or as a multi-turn chat session."""
from __future__ import annotations

import asyncio
import os
from typing import Any
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher

from .config import MCP_DIR, SERVER_NAME, TRAVEL_TOOLS, AgentConfig, mcp_command, mcp_name
from .guard import Approver, ToolGuard, deny_all
from .hooks import AgentHooks, EventSink
from .kafka.producer import KafkaEventSink, chain
from .prompts import system_prompt
from .trace import RunTrace
from .ui_tools import UI_SERVER, UI_TOOLS, build_ui_server


def build_options(cfg: AgentConfig, hooks: AgentHooks | ToolGuard, ui_server: Any = None) -> ClaudeAgentOptions:
    """ui_server: in-process display tools for the web UI (see ui_tools.py); None for CLI/evals."""
    if isinstance(hooks, ToolGuard):
        hooks = AgentHooks(hooks)
    cmd = mcp_command()
    ui_names = [f"mcp__{UI_SERVER}__{t}" for t in UI_TOOLS] if ui_server is not None else []
    return ClaudeAgentOptions(
        system_prompt=system_prompt(cfg.max_flight_searches, web=ui_server is not None),
        model=cfg.model,
        # No built-in tools (Bash, files, web): the agent can only use the travel server.
        tools=[],
        mcp_servers={
            SERVER_NAME: {
                "type": "stdio",
                "command": cmd[0],
                "args": cmd[1:],
                # Pass the full environment plus overrides, in case the CLI replaces rather than
                # merges (Python on Windows won't start without SYSTEMROOT etc.).
                **({"env": {**os.environ, **cfg.mcp_env}} if cfg.mcp_env else {}),
            },
            **({UI_SERVER: ui_server} if ui_server is not None else {}),
        },
        strict_mcp_config=True,  # ignore any MCP servers from the user's Claude config
        setting_sources=[],  # ...and their CLAUDE.md / settings
        allowed_tools=[mcp_name(t) for t in TRAVEL_TOOLS] + ui_names,
        # Guardrails run before the permission check and can still deny allowed tools.
        hooks={
            # One combined hook: guard decides first; only allowed calls are timed and reported.
            "PreToolUse": [HookMatcher(matcher=None, hooks=[hooks.pre])],
            "PostToolUse": [HookMatcher(matcher=None, hooks=[hooks.post])],
            "PostToolUseFailure": [HookMatcher(matcher=None, hooks=[hooks.post_failure])],
        },
        max_turns=cfg.max_turns,
        max_budget_usd=cfg.max_budget_usd,
        cwd=str(MCP_DIR),
        env=cfg.env,
    )


class TravelAgent:
    """One conversation. `ask()` can be called repeatedly; context carries over."""

    def __init__(
        self, cfg: AgentConfig, approver: Approver = deny_all, on_event: EventSink | None = None,
        ui: bool | None = None, kafka: KafkaEventSink | None = None,
    ) -> None:
        self.cfg = cfg
        ui = cfg.ui if ui is None else ui
        ui_names = frozenset(f"mcp__{UI_SERVER}__{t}" for t in UI_TOOLS) if ui else frozenset()
        self.guard = ToolGuard(cfg.max_flight_searches, approver, ui_tools=ui_names)
        # Optional Kafka sink (None unless KAFKA_BOOTSTRAP is set), after the existing sink.
        self.kafka = kafka if kafka is not None else KafkaEventSink.for_config(cfg)
        self.hooks = AgentHooks(self.guard, emit=chain(on_event, self.kafka))
        self.timer = self.hooks.timer
        self.ui_server = None
        if ui:
            async def _emit(event: dict) -> None:
                await self.hooks._send(event)

            self.ui_server, _ = build_ui_server(self.hooks.registry, _emit)
        self._client: ClaudeSDKClient | None = None

    async def __aenter__(self) -> "TravelAgent":
        self._client = ClaudeSDKClient(options=build_options(self.cfg, self.hooks, self.ui_server))
        await self._client.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client:
            await self._client.disconnect()

    async def ask(self, prompt: str, save: bool = True) -> RunTrace:
        assert self._client, "use `async with TravelAgent(...)`"
        self.guard.reset()
        denied_before = len(self.guard.denied)
        trace = RunTrace(prompt=prompt, model=self.cfg.model)
        if self.kafka:
            self.kafka.start_run()
        await self._client.query(prompt)
        async for message in self._client.receive_response():
            trace.add(message)
        trace.denied = self.guard.denied[denied_before:]
        trace.apply_timings(self.timer.durations_ms)
        if save:
            trace.save(self.cfg.runs_dir)
        if self.kafka:
            self.kafka.finish_run(trace)
        return trace


@asynccontextmanager
async def open_agent(
    cfg: AgentConfig, approver: Approver = deny_all, on_event: EventSink | None = None,
    kafka: KafkaEventSink | None = None,
) -> AsyncIterator[TravelAgent]:
    async with TravelAgent(cfg, approver, on_event, kafka=kafka) as agent:
        yield agent


def is_transient_auth_error(trace: RunTrace) -> bool:
    """Shared Claude Code login: another Claude process refreshing the token at the same moment."""
    return bool(trace.error) and "refresh oauth token" in trace.error.lower()


LOGIN_HINT = (
    "Your Claude login has expired. Sign in again: open a terminal, run `claude`, type /login and "
    "follow the browser prompt. Then retry. (Or set ANTHROPIC_API_KEY in .env to use an API key.)"
)


def is_login_expired(trace: RunTrace) -> bool:
    """Not a race: the stored Claude Code login itself has expired and needs a fresh /login."""
    e = (trace.error or "").lower()
    return "oauth" in e and ("expired" in e or "could not be refreshed" in e) and not is_transient_auth_error(trace)


async def ask_once(
    prompt: str,
    cfg: AgentConfig,
    approver: Approver = deny_all,
    retries: int = 2,
    retry_delay_s: float = 20.0,
    on_event: EventSink | None = None,
) -> RunTrace:
    # Kafka (if on): one run_id and seq across retry attempts; the run record is published once.
    kafka = KafkaEventSink.for_config(cfg)
    extra = {"kafka": kafka} if kafka else {}
    if kafka:
        kafka.pin()
    for attempt in range(retries + 1):
        async with open_agent(cfg, approver, on_event, **extra) as agent:
            trace = await agent.ask(prompt, save=False)
        if not is_transient_auth_error(trace) or attempt == retries:
            break
        await asyncio.sleep(retry_delay_s)
    trace.save(cfg.runs_dir)
    if kafka:
        kafka.finish_run(trace, force=True)
    return trace
