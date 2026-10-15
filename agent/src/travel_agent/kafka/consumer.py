"""The consumer loop the four consumers share.

At-least-once: offsets are committed manually, *after* a message is handled. If a consumer stops
between handling and committing, the message comes again on restart, so every handler is idempotent
(overwrite by run_id, or dedupe on (run_id, seq)).

- A malformed envelope, or a payload the handler can't use (`Unprocessable`), goes to the DLQ with
  the error and its source topic/partition/offset in headers, then is committed so it isn't retried
  forever. If the DLQ write itself fails, the loop stops without committing.
- Any other handler error (disk full, a bug) stops the loop without committing: fix it and restart,
  and the message is handled again.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .common import load_client
from .envelope import EnvelopeError, decode

log = logging.getLogger("travel_agent.kafka")
OFFSET_BEGINNING = -2  # librdkafka's logical offset

Handler = Callable[[dict[str, Any], Any], None]


class Unprocessable(Exception):
    """The message is well-formed JSON but this consumer can never handle it: send it to the DLQ."""


class DLQUnavailable(RuntimeError):
    pass


@dataclass
class Stats:
    handled: int = 0
    dead_lettered: int = 0
    errors: int = 0


def make_consumer(bootstrap: str, group: str, reset: str = "earliest") -> Any:
    """reset: where a group with no committed offset starts ("earliest" or "latest")."""
    ck = load_client()
    return ck.Consumer({
        "bootstrap.servers": bootstrap,
        "group.id": group,
        "enable.auto.commit": False,  # commit after processing, below
        "auto.offset.reset": reset,
        "client.id": f"travel-agent-{group}",
    }, logger=logging.getLogger("travel_agent.kafka.librdkafka"))


def make_dlq_producer(bootstrap: str) -> Any:
    ck = load_client()
    return ck.Producer({"bootstrap.servers": bootstrap, "enable.idempotence": True, "acks": "all",
                        "message.timeout.ms": 10_000, "client.id": "travel-agent-dlq"},
                       logger=logging.getLogger("travel_agent.kafka.librdkafka"))


class ConsumerLoop:
    def __init__(self, consumer: Any, topics: list[str], handler: Handler, group: str,
                 dlq_producer: Any = None, dlq_topic: str | None = None, from_beginning: bool = False,
                 commit: bool = True) -> None:
        self.consumer, self.topics, self.handler, self.group = consumer, topics, handler, group
        self.dlq_producer, self.dlq_topic = dlq_producer, dlq_topic
        self.from_beginning, self.commit = from_beginning, commit
        self.assigned_at: float | None = None
        self._rewound: set[tuple[str, int]] = set()
        self.stats = Stats()

    def _on_assign(self, consumer: Any, partitions: list[Any]) -> None:
        if self.from_beginning:
            for p in partitions:
                if (p.topic, p.partition) not in self._rewound:
                    p.offset = OFFSET_BEGINNING
                    self._rewound.add((p.topic, p.partition))
            consumer.assign(partitions)
        self.assigned_at = time.monotonic()

    def _dead_letter(self, msg: Any, error: str) -> None:
        if self.dlq_producer is None or not self.dlq_topic:
            log.warning("skipping unprocessable message %s[%s]@%s: %s", msg.topic(), msg.partition(),
                        msg.offset(), error)
            return
        headers = [("error", error[:1000].encode()), ("source.topic", msg.topic().encode()),
                   ("source.partition", str(msg.partition()).encode()),
                   ("source.offset", str(msg.offset()).encode()), ("consumer.group", self.group.encode())]
        self.dlq_producer.produce(self.dlq_topic, key=msg.key(), value=msg.value(), headers=headers)
        if self.dlq_producer.flush(10):
            raise DLQUnavailable(f"could not write to {self.dlq_topic}; stopping without committing")
        self.stats.dead_lettered += 1

    def handle(self, msg: Any) -> None:
        if msg.error():
            log.warning("consumer error: %s", msg.error())
            self.stats.errors += 1
            return
        try:
            env = decode(msg.value())
            self.handler(env, msg)
            self.stats.handled += 1
        except (EnvelopeError, Unprocessable) as exc:
            self._dead_letter(msg, f"{type(exc).__name__}: {exc}")
        # Any other exception propagates: no commit, so the message is redelivered after a restart.
        if self.commit:
            self.consumer.commit(message=msg, asynchronous=False)

    def run(self, idle_s: float | None = None, poll_s: float = 0.5,
            should_stop: Callable[[], bool] = lambda: False) -> Stats:
        """Consume until should_stop(), or until nothing arrives for idle_s seconds after the
        partitions were assigned (None = forever, Ctrl+C to stop)."""
        self.consumer.subscribe(self.topics, on_assign=self._on_assign)
        last = time.monotonic()
        try:
            while not should_stop():
                msg = self.consumer.poll(poll_s)
                now = time.monotonic()
                if msg is None:
                    started = self.assigned_at or 0.0
                    if idle_s is not None and self.assigned_at is not None and now - max(last, started) >= idle_s:
                        break
                    continue
                last = now
                self.handle(msg)
        finally:
            self.consumer.close()
        return self.stats
