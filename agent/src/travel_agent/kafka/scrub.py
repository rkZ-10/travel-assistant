"""Remove key-like values before anything is published. Applied to both topics: tool inputs in
agent.events and prompts, answers and tool results in agent.runs (a key pasted into a prompt must
not reach the log)."""
from __future__ import annotations

import os
import re
from collections.abc import Iterable
from typing import Any

from dotenv import dotenv_values

from ..config import REPO_ROOT

REDACTED = "[redacted]"
ENV_SECRETS = ("ANTHROPIC_API_KEY", "SERPAPI_KEY", "AIRLABS_API_KEY")
# Dict fields whose value is always a secret, whatever it looks like. (Not booking_token: that's a
# public Google Flights search token the cards and evals rely on.)
SECRET_FIELDS = {"api_key", "apikey", "anthropic_api_key", "serpapi_key", "airlabs_api_key", "x-api-key",
                 "authorization", "password", "secret", "access_token", "refresh_token"}
_PATTERNS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), REDACTED),  # Anthropic keys (typed keys must look like this)
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), REDACTED),  # other sk- style keys
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/\-]{16,}=*"), r"\1" + REDACTED),
    (re.compile(r"(?i)([?&](?:api_key|apikey|access_key|key|token)=)[^&\s\"'<>]+"), r"\1" + REDACTED),
    (re.compile(r"\b[0-9a-f]{64}\b"), REDACTED),  # SerpApi-style 64-hex keys
]


class Scrubber:
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Exact values first (longest first), then patterns. Short values would redact ordinary text.
        self.literals = sorted({s.strip() for s in secrets if s and len(s.strip()) >= 8}, key=len, reverse=True)

    @classmethod
    def from_env(cls, extra: Iterable[str] = ()) -> "Scrubber":
        """The .env / environment API keys plus `extra` (e.g. a key typed into the web UI)."""
        dot = dotenv_values(REPO_ROOT / ".env")
        values = [v for name in ENV_SECRETS for v in (os.environ.get(name), dot.get(name)) if v]
        return cls([*values, *extra])

    def text(self, s: str) -> str:
        for lit in self.literals:
            if lit in s:
                s = s.replace(lit, REDACTED)
        for pattern, repl in _PATTERNS:
            s = pattern.sub(repl, s)
        return s

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {k: (REDACTED if isinstance(k, str) and k.lower() in SECRET_FIELDS and v else self(v))
                    for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self(v) for v in obj]
        return obj
