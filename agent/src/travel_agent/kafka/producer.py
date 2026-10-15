"""Publish agent events and finished runs. Fails open: nothing here may block or break a tool call,
the web UI or the CLI.

- `produce()` only queues locally (librdkafka sends from its own threads); `poll(0)` after each
  produce serves delivery callbacks without waiting. No blocking `flush()` inside a request.
- The local queue is small and messages time out after 10 s. When the queue is full, `produce()`
  raises BufferError and that event is dropped with a rate-limited warning (not drop-oldest).
- At-least-once: `enable.idempotence` + `acks=all`, so broker-side retries don't duplicate, but a
  producer can still resend after a timeout. Consumers dedupe on (run_id, seq) or overwrite by key.
- CLI exits call `flush_publishers(2)` once; anything still queued is purged and counted.
"""
from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from typing import Any

from ..config import AgentConfig
from . import envelope
from .common import KafkaUnavailable, Topics, load_client
from .scrub import Scrubber

log = logging.getLogger("travel_agent.kafka")

PRODUCER_CONFIG = {
    "enable.idempotence": True,
    "acks": "all",
    "queue.buffering.max.messages": 1000,  # bounded local buffer
    "message.timeout.ms": 10_000,  # give up on a message after ~10 s
    "linger.ms": 5,
    "client.id": "travel-agent",
}


class RateLimitedLog:
    """At most one warning per key per interval, with a count of what was suppressed."""

    def __init__(self, logger: logging.Logger = log, interval_s: float = 60.0) -> None:
        self.logger, self.interval_s = logger, interval_s
        self._last: dict[str, float] = {}
        self._suppressed: dict[str, int] = {}

    def warn(self, key: str, msg: str) -> None:
        now = time.monotonic()
        if now - self._last.get(key, -1e9) < self.interval_s:
            self._suppressed[key] = self._suppressed.get(key, 0) + 1
            return
        n = self._suppressed.pop(key, 0)
        self._last[key] = now
        self.logger.warning(msg + (f" ({n} similar suppressed)" if n else ""))


class _RateLimitFilter(logging.Filter):
    """librdkafka retries a dead broker every few seconds; keep its log lines rate-limited too."""

    def __init__(self, interval_s: float = 60.0) -> None:
        super().__init__()
        self.interval_s, self._last = interval_s, {}

    def filter(self, record: logging.LogRecord) -> bool:
        key = record.getMessage()[:60]
        now = time.monotonic()
        if now - self._last.get(key, -1e9) < self.interval_s:
            return False
        self._last[key] = now
        return True


class Publisher:
    """Wraps one confluent_kafka.Producer (or a fake with produce/poll/flush). Never raises."""

    def __init__(self, producer: Any, topics: Topics, warn: RateLimitedLog | None = None) -> None:
        self.producer, self.topics = producer, topics
        self.warn = warn or RateLimitedLog()
        self.sent = self.delivered = self.dropped = self.undelivered = 0

    def _on_delivery(self, err: Any, _msg: Any) -> None:
        if err is None:
            self.delivered += 1
        else:
            self.undelivered += 1
            self.warn.warn("delivery", f"Kafka: event not delivered ({err}); the agent carries on without it")

    def publish(self, topic: str, key: str | None, env: dict[str, Any]) -> bool:
        try:
            self.producer.produce(topic, key=key.encode() if key else None, value=envelope.encode(env),
                                  on_delivery=self._on_delivery)
            self.sent += 1
            return True
        except BufferError:
            self.dropped += 1
            self.warn.warn("buffer", "Kafka: local queue full (broker unreachable?); dropping events")
        except Exception as exc:  # noqa: BLE001 - fail open
            self.dropped += 1
            self.warn.warn("produce", f"Kafka: produce failed ({type(exc).__name__}: {exc}); dropping event")
        finally:
            try:
                self.producer.poll(0)
            except Exception:  # noqa: BLE001
                pass
        return False

    def flush(self, timeout_s: float = 2.0) -> int:
        """Wait up to timeout_s for queued events; purge and report what's left. CLI exit only."""
        try:
            left = self.producer.flush(timeout_s)
            if left:
                purge = getattr(self.producer, "purge", None)
                if purge:
                    purge()
                    self.producer.poll(0)
        except Exception as exc:  # noqa: BLE001
            log.warning("Kafka: flush failed (%s)", exc)
            return -1
        lost = left + self.undelivered
        if lost:
            log.warning("Kafka: %d event(s) were not delivered (broker unreachable?)", lost)
        return lost


_publishers: dict[tuple[str, str], Publisher | None] = {}


def _make_producer(bootstrap: str, warn: RateLimitedLog) -> Any:
    ck = load_client()
    rd_log = logging.getLogger("travel_agent.kafka.librdkafka")
    if not rd_log.filters:
        rd_log.addFilter(_RateLimitFilter())

    def on_error(err: Any) -> None:
        warn.warn(f"err:{err.code()}", f"Kafka: {err.str()}; events are queued for up to 10 s, then dropped")

    return ck.Producer({"bootstrap.servers": bootstrap, **PRODUCER_CONFIG, "error_cb": on_error}, logger=rd_log)


def get_publisher(cfg: AgentConfig, factory: Callable[[str, RateLimitedLog], Any] | None = None) -> Publisher | None:
    """One shared Publisher per (bootstrap, prefix) per process; None when Kafka is off or unusable."""
    if not cfg.kafka_bootstrap:
        return None
    key = (cfg.kafka_bootstrap, cfg.kafka_topic_prefix)
    if key not in _publishers:
        warn = RateLimitedLog()
        try:
            _publishers[key] = Publisher((factory or _make_producer)(cfg.kafka_bootstrap, warn),
                                         Topics(cfg.kafka_topic_prefix), warn)
        except KafkaUnavailable as exc:
            log.warning("KAFKA_BOOTSTRAP is set but %s Continuing without Kafka.", exc)
            _publishers[key] = None
        except Exception as exc:  # noqa: BLE001 - e.g. bad config: run without Kafka
            log.warning("Kafka producer not started (%s); continuing without Kafka", exc)
            _publishers[key] = None
    return _publishers[key]


def flush_publishers(timeout_s: float = 2.0) -> int:
    """Called once when a CLI command exits. Returns the number of undelivered events."""
    return sum(max(p.flush(timeout_s), 0) for p in _publishers.values() if p is not None)


class KafkaEventSink:
    """Turns hook events into envelopes for one agent session. Call `start_run()` at the start of a
    run and `finish_run(trace)` at the end. Sync, never raises, never waits on the network."""

    def __init__(self, publisher: Publisher, scrubber: Scrubber, source: str = "cli",
                 case_id: str | None = None, eval_meta: dict[str, Any] | None = None) -> None:
        self.publisher, self.scrub = publisher, scrubber
        self.source, self.case_id, self.eval_meta = source, case_id, eval_meta
        self.run_id: str | None = None
        self.seq = 0
        self._pinned = False

    @classmethod
    def for_config(cls, cfg: AgentConfig) -> "KafkaEventSink | None":
        publisher = get_publisher(cfg)
        if publisher is None:
            return None
        meta = dict(cfg.run_meta)
        case_id = meta.pop("case_id", None)
        # cfg.env holds the API key in use, including one typed into the web UI: never publish it.
        return cls(publisher, Scrubber.from_env(extra=cfg.env.values()), cfg.run_source,
                   case_id, meta or None)

    def start_run(self, run_id: str | None = None) -> str:
        if not self._pinned:
            self.run_id, self.seq = run_id or str(uuid.uuid4()), 0
        return self.run_id  # type: ignore[return-value]

    def pin(self, run_id: str | None = None) -> str:
        """ask_once: keep one run_id (and seq) across retry attempts; it publishes the run itself."""
        self._pinned = False
        rid = self.start_run(run_id)
        self._pinned = True
        return rid

    def _envelope(self, type: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_id is None:
            self.start_run()
        self.seq += 1
        return envelope.make(self.run_id, self.seq, self.source, type, self.scrub(payload),  # type: ignore[arg-type]
                             self.case_id, self.eval_meta)

    def __call__(self, event: dict[str, Any]) -> None:
        try:
            if event.get("type") not in envelope.EVENT_TYPES:  # e.g. flight_cards: UI display only
                return
            self.publisher.publish(self.publisher.topics.events, self.run_id or self.start_run(),
                                   self._envelope(event["type"], dict(event)))
        except Exception as exc:  # noqa: BLE001 - fail open
            self.publisher.warn.warn("sink", f"Kafka: event skipped ({type(exc).__name__}: {exc})")

    def finish_run(self, trace: Any, force: bool = False) -> None:
        """Publish the RunTrace to agent.runs. While pinned, only the caller (force=True) publishes."""
        if self._pinned and not force:
            return
        try:
            env = self._envelope(envelope.RUN_FINISHED, trace.to_dict())
            self.publisher.publish(self.publisher.topics.runs, self.run_id, env)
        except Exception as exc:  # noqa: BLE001 - fail open
            self.publisher.warn.warn("sink", f"Kafka: run record skipped ({type(exc).__name__}: {exc})")


def chain(first: Callable[[dict], Any] | None, kafka: KafkaEventSink | None) -> Callable[[dict], Any] | None:
    """Existing sink (WebSocket, CLI printer) first and unchanged, then Kafka."""
    if kafka is None:
        return first
    if first is None:
        return kafka

    async def both(event: dict) -> None:
        result = first(event)
        if hasattr(result, "__await__"):
            await result
        kafka(event)

    return both
