"""Operational commands: create topics (idempotent)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .common import TOPIC_SPECS, Topics, load_admin


def admin_client(bootstrap: str) -> Any:
    return load_admin().AdminClient({"bootstrap.servers": bootstrap})


def init_topics(admin: Any, topics: Topics, new_topic: Callable[..., Any] | None = None,
                timeout_s: float = 10.0) -> list[tuple[str, str]]:
    """Create any missing topics. Returns (name, "created" | "exists") per topic; safe to re-run."""
    if new_topic is None:
        new_topic = load_admin().NewTopic
    specs = [new_topic(topics.prefix + name, num_partitions=parts, replication_factor=1, config=conf)
             for name, parts, conf in TOPIC_SPECS]
    futures = admin.create_topics(specs, request_timeout=timeout_s)
    out = []
    for name, fut in futures.items():
        try:
            fut.result()
            out.append((name, "created"))
        except Exception as exc:  # noqa: BLE001 - KafkaException; only "already exists" is fine
            err = exc.args[0] if exc.args else None
            if getattr(err, "name", lambda: "")() == "TOPIC_ALREADY_EXISTS":
                out.append((name, "exists"))
            else:
                raise
    return out
