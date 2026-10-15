"""Operational commands: create topics (idempotent)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .common import TOPIC_SPECS, Topics, load_admin, load_client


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


# --- status / lag / dlq: plain-text reports -------------------------------------------------------

Part = tuple[str, int]


def topic_partitions(admin: Any, names: list[str], timeout_s: float = 10.0) -> dict[str, list[int]]:
    md = admin.list_topics(timeout=timeout_s)
    return {t: sorted(md.topics[t].partitions) for t in names if t in md.topics and md.topics[t].error is None}


def watermarks(consumer: Any, parts: dict[str, list[int]], timeout_s: float = 10.0) -> dict[Part, tuple[int, int]]:
    tp = load_client().TopicPartition
    return {(t, p): consumer.get_watermark_offsets(tp(t, p), timeout=timeout_s, cached=False)
            for t, ps in parts.items() for p in ps}


def group_ids(admin: Any, timeout_s: float = 10.0) -> list[str]:
    return sorted(g.group_id for g in admin.list_consumer_groups(request_timeout=timeout_s).result().valid)


def committed_offsets(admin: Any, group: str, timeout_s: float = 10.0) -> dict[Part, int]:
    req = load_client().ConsumerGroupTopicPartitions(group)
    res = admin.list_consumer_group_offsets([req], request_timeout=timeout_s)[group].result()
    return {(tp.topic, tp.partition): tp.offset for tp in res.topic_partitions or [] if tp.offset >= 0}


def format_status(marks: dict[Part, tuple[int, int]], missing: list[str]) -> str:
    lines = [f"{'topic':<28} {'part':>4} {'first':>8} {'next':>8}"]
    for (t, p), (lo, hi) in sorted(marks.items()):
        lines.append(f"{t:<28} {p:>4} {lo:>8} {hi:>8}")
    lines += [f"{t:<28} missing: run `travel-agent kafka init`" for t in missing]
    return "\n".join(lines)


def lag_rows(committed: dict[str, dict[Part, int]], marks: dict[Part, tuple[int, int]]) -> list[tuple]:
    """(group, topic, partition, committed, end, lag) for every partition of a topic the group has
    committed on. A partition it never committed counts from the start of the log."""
    rows = []
    for group, offs in sorted(committed.items()):
        topics = {t for t, _ in offs}
        for (t, p), (lo, hi) in sorted(marks.items()):
            if t in topics:
                c = offs.get((t, p))
                rows.append((group, t, p, c, hi, hi - (c if c is not None else lo)))
    return rows


def format_lag(rows: list[tuple]) -> str:
    if not rows:
        return "No consumer group has committed offsets on these topics yet."
    lines = [f"{'group':<36} {'topic':<20} {'part':>4} {'committed':>9} {'end':>8} {'lag':>6}"]
    for g, t, p, c, hi, lag in rows:
        lines.append(f"{g:<36} {t:<20} {p:>4} {'-' if c is None else c:>9} {hi:>8} {lag:>6}")
    return "\n".join(lines)


def recent_dead_letters(consumer: Any, marks: dict[Part, tuple[int, int]], n: int = 10,
                        timeout_s: float = 10.0) -> list[Any]:
    """The last n messages of each DLQ partition, read without a group commit."""
    import time

    tp = load_client().TopicPartition
    want = {(t, p): hi for (t, p), (lo, hi) in marks.items() if hi > lo}
    if not want:
        return []
    consumer.assign([tp(t, p, max(lo, hi - n)) for (t, p), (lo, hi) in marks.items() if hi > lo])
    out, deadline = [], time.monotonic() + timeout_s
    while want and time.monotonic() < deadline:
        msg = consumer.poll(0.5)
        if msg is None or msg.error():
            continue
        out.append(msg)
        if msg.offset() + 1 >= want.get((msg.topic(), msg.partition()), 0):
            want.pop((msg.topic(), msg.partition()), None)
    return out


def format_dead_letter(msg: Any, preview: int = 200) -> str:
    h = {k: (v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)) for k, v in (msg.headers() or [])}
    value = (msg.value() or b"").decode("utf-8", "replace")
    value = value if len(value) <= preview else value[:preview] + "…"
    return (f"[{msg.partition()}@{msg.offset()}] from {h.get('source.topic', '?')}[{h.get('source.partition', '?')}]"
            f"@{h.get('source.offset', '?')} group={h.get('consumer.group', '?')}\n"
            f"  error: {h.get('error', '?')}\n  value: {value}")
