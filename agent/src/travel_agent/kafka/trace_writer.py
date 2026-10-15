"""trace-writer consumer: agent.runs -> one trace file per run, same JSON as RunTrace.save().

Writes to its own directory (default .data/kafka_runs/) because ask() still saves to
.data/agent_runs/ itself, and two writers must not race on the same files. Idempotent: the file is
named by run_id and overwritten, so redelivery or a rebuild from offset 0 gives the same files.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from ..config import REPO_ROOT
from ..trace import RunTrace
from .consumer import Unprocessable
from .envelope import RUN_FINISHED

DEFAULT_DIR = REPO_ROOT / ".data" / "kafka_runs"
GROUP = "trace-writer"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")  # run_id becomes a file name


def parse_trace(env: dict[str, Any]) -> RunTrace:
    try:
        return RunTrace.from_dict(env["payload"])
    except (TypeError, KeyError, ValueError) as exc:
        raise Unprocessable(f"payload is not a RunTrace: {exc}") from exc


def safe_id(value: Any, what: str = "run_id") -> str:
    if not isinstance(value, str) or not SAFE_ID.match(value) or ".." in value:
        raise Unprocessable(f"unsafe {what} for a file name: {value!r}")
    return value


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class TraceWriter:
    def __init__(self, out_dir: Path = DEFAULT_DIR, out=print) -> None:
        self.out_dir, self.out = Path(out_dir), out

    def __call__(self, env: dict[str, Any], _msg: Any = None) -> None:
        if env["type"] != RUN_FINISHED:
            return
        path = self.out_dir / f"{safe_id(env['run_id'])}.json"
        write_atomic(path, parse_trace(env).to_json())
        self.out(f"wrote {path.name} ({env['source']})")
