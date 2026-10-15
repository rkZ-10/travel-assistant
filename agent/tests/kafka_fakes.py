"""In-memory stand-ins for confluent_kafka's Producer and Consumer, so tests never need a broker."""
from __future__ import annotations

from typing import Any


class FakeProducer:
    """capacity: like queue.buffering.max.messages (BufferError when full). fail: raise on produce."""

    def __init__(self, capacity: int = 1000, fail: Exception | None = None, deliver: bool = True) -> None:
        self.capacity, self.fail, self.deliver = capacity, fail, deliver
        self.queue: list[tuple[Any, ...]] = []
        self.sent: list[tuple[Any, ...]] = []
        self.polls = self.purged = 0

    def produce(self, topic, key=None, value=None, on_delivery=None, headers=None):
        if self.fail:
            raise self.fail
        if len(self.queue) >= self.capacity:
            raise BufferError("Local: Queue full")
        self.queue.append((topic, key, value, on_delivery, headers))

    def poll(self, _timeout=None):
        self.polls += 1
        if self.deliver:
            for topic, key, value, cb, headers in self.queue:
                self.sent.append((topic, key, value) if headers is None else (topic, key, value, headers))
                if cb:
                    cb(None, None)
            self.queue.clear()
        return 0

    def flush(self, _timeout=None):
        self.poll(0)
        return len(self.queue)

    def purge(self):
        self.purged += len(self.queue)
        self.queue.clear()


class FakeError:
    def __init__(self, text="boom"):
        self.text = text

    def __str__(self):
        return self.text


class FakeMessage:
    def __init__(self, topic, partition, offset, key, value, headers=None, error=None):
        self._t, self._p, self._o, self._k, self._v, self._h, self._e = (
            topic, partition, offset, key, value, headers, error)

    def topic(self):
        return self._t

    def partition(self):
        return self._p

    def offset(self):
        return self._o

    def key(self):
        return self._k

    def value(self):
        return self._v

    def headers(self):
        return self._h

    def error(self):
        return self._e


class FakeConsumer:
    """Serves a fixed list of messages, then None. Records commits (enable.auto.commit=false)."""

    def __init__(self, messages: list[FakeMessage]) -> None:
        self.messages = list(messages)
        self.pos = 0
        self.committed: list[tuple[str, int, int]] = []
        self.closed = False

    def subscribe(self, topics, on_assign=None):
        self.topics = topics
        if on_assign:
            on_assign(self, [])

    def assign(self, partitions):
        self.assigned = partitions

    def poll(self, _timeout=None):
        if self.pos >= len(self.messages):
            return None
        msg = self.messages[self.pos]
        self.pos += 1
        return msg

    def commit(self, message=None, asynchronous=True):
        self.committed.append((message.topic(), message.partition(), message.offset() + 1))

    def close(self):
        self.closed = True


SEARCH_INPUT = {"origin": "HYD", "destination": "MAA", "date": "2026-10-14"}
SEARCH_RESULT = '{"flights": [{"flight": "6E 243", "price_inr": 4512}]}'


class FakeSDKClient:
    """Stands in for ClaudeSDKClient: drives the real hooks (guard, timer, events) for one
    search_flights call, then answers. No model, no MCP server, no quota."""

    def __init__(self, options: Any) -> None:
        self.options = options

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass

    async def query(self, prompt: str) -> None:
        self.prompt = prompt

    async def receive_response(self):
        from claude_agent_sdk import (AssistantMessage, ResultMessage, TextBlock, ToolResultBlock,
                                      ToolUseBlock, UserMessage)

        hooks = self.options.hooks
        pre, post = hooks["PreToolUse"][0].hooks[0], hooks["PostToolUse"][0].hooks[0]
        call = {"tool_name": "mcp__travel__search_flights", "tool_input": SEARCH_INPUT}
        denied = await pre(call, "t1", None)
        yield AssistantMessage(content=[ToolUseBlock("t1", call["tool_name"], SEARCH_INPUT)], model="m")
        if not denied:
            await post({**call, "tool_response": SEARCH_RESULT}, "t1", None)
            yield UserMessage(content=[ToolResultBlock("t1", SEARCH_RESULT, False)])
        answer = "6E 243 at ₹4,512."
        yield AssistantMessage(content=[TextBlock(answer)], model="m")
        yield ResultMessage(subtype="success", duration_ms=10, duration_api_ms=5, is_error=False, num_turns=2,
                            session_id="s1", total_cost_usd=0.0, usage={}, result=answer)


def patch_for_cli(runs_dir) -> None:
    """For subprocess tests of `travel-agent ask`: fake SDK client, traces in a temp dir."""
    from pathlib import Path

    from travel_agent import config, runner

    runner.ClaudeSDKClient = FakeSDKClient
    load = config.AgentConfig.load.__func__

    def load_to_tmp(cls, **overrides):
        cfg = load(cls, **overrides)
        cfg.runs_dir = Path(runs_dir)
        return cfg

    config.AgentConfig.load = classmethod(load_to_tmp)
