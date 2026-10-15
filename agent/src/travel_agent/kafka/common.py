"""Topic names and settings, and the lazy client import."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

EVENTS, RUNS, DLQ = "agent.events", "agent.runs", "agent.events.dlq"
DAY_MS = 24 * 3600 * 1000

# (base name, partitions, topic config). One broker, so replication factor 1.
TOPIC_SPECS: list[tuple[str, int, dict[str, str]]] = [
    # Quotas are monthly, so keep 35 days: the quota tally can rebuild a month from offset 0.
    (EVENTS, 3, {"retention.ms": str(35 * DAY_MS)}),
    # Latest record per run_id, kept indefinitely; trace writer and scorer rebuild from it.
    (RUNS, 3, {"cleanup.policy": "compact"}),
    (DLQ, 1, {"retention.ms": str(35 * DAY_MS)}),
]


class KafkaUnavailable(RuntimeError):
    pass


def load_client() -> Any:
    try:
        import confluent_kafka
    except ImportError as exc:
        raise KafkaUnavailable(
            "Kafka support isn't installed. Run: cd agent; python -m uv sync --extra dev --extra kafka"
        ) from exc
    return confluent_kafka


def load_admin() -> Any:
    load_client()  # same friendly error if the extra is missing
    import confluent_kafka.admin

    return confluent_kafka.admin


@dataclass(frozen=True)
class Topics:
    prefix: str = ""

    @property
    def events(self) -> str:
        return self.prefix + EVENTS

    @property
    def runs(self) -> str:
        return self.prefix + RUNS

    @property
    def dlq(self) -> str:
        return self.prefix + DLQ
