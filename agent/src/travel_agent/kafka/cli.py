"""`travel-agent kafka ...` subcommands. The Kafka client is imported only when one of them runs."""
from __future__ import annotations

import argparse

from ..config import AgentConfig
from .common import KafkaUnavailable, Topics

COMMANDS = {"kafka"}


def _bootstrap(cfg: AgentConfig) -> str:
    if not cfg.kafka_bootstrap:
        raise KafkaUnavailable("KAFKA_BOOTSTRAP isn't set (e.g. 127.0.0.1:9092); see docs/kafka.md")
    return cfg.kafka_bootstrap


def _init(args: argparse.Namespace, cfg: AgentConfig) -> int:
    from .admin import admin_client, init_topics

    for name, status in init_topics(admin_client(_bootstrap(cfg)), Topics(cfg.kafka_topic_prefix)):
        print(f"{name:<32} {status}")
    return 0


def add_parsers(sub: argparse._SubParsersAction) -> None:
    k = sub.add_parser("kafka", help="optional event stream: topics and operations (docs/kafka.md)")
    ks = k.add_subparsers(dest="kafka_cmd", required=True)
    ks.add_parser("init", help="create the topics (idempotent)").set_defaults(kafka_fn=_init)


def run(args: argparse.Namespace) -> int:
    cfg = AgentConfig.load()
    try:
        return args.kafka_fn(args, cfg)
    except KafkaUnavailable as exc:
        print(f"error: {exc}")
        return 2
