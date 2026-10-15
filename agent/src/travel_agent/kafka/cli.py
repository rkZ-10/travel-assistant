"""`travel-agent kafka ...` subcommands. The Kafka client is imported only when one of them runs."""
from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..config import AgentConfig
from .common import KafkaUnavailable, Topics

COMMANDS = {"kafka", "events"}


def _bootstrap(cfg: AgentConfig) -> str:
    if not cfg.kafka_bootstrap:
        raise KafkaUnavailable("KAFKA_BOOTSTRAP isn't set (e.g. 127.0.0.1:9092); see docs/kafka.md")
    return cfg.kafka_bootstrap


def _init(args: argparse.Namespace, cfg: AgentConfig) -> int:
    from .admin import admin_client, init_topics

    for name, status in init_topics(admin_client(_bootstrap(cfg)), Topics(cfg.kafka_topic_prefix)):
        print(f"{name:<32} {status}")
    return 0


def _admin_and_reader(cfg: AgentConfig) -> tuple[Any, Any, Topics]:
    from .admin import admin_client
    from .consumer import make_consumer

    bootstrap = _bootstrap(cfg)
    # A reader for watermarks/DLQ only: no subscribe, no commits.
    return admin_client(bootstrap), make_consumer(bootstrap, "travel-agent-ops", "earliest"), Topics(cfg.kafka_topic_prefix)


def _status(args: argparse.Namespace, cfg: AgentConfig) -> int:
    from .admin import format_status, topic_partitions, watermarks

    admin, reader, topics = _admin_and_reader(cfg)
    names = [topics.events, topics.runs, topics.dlq]
    try:
        parts = topic_partitions(admin, names)
        print(f"broker {cfg.kafka_bootstrap}: {len(parts)}/{len(names)} topics")
        print(format_status(watermarks(reader, parts), [t for t in names if t not in parts]))
    finally:
        reader.close()
    return 0


def _lag(args: argparse.Namespace, cfg: AgentConfig) -> int:
    from .admin import committed_offsets, format_lag, group_ids, lag_rows, topic_partitions, watermarks

    admin, reader, topics = _admin_and_reader(cfg)
    try:
        marks = watermarks(reader, topic_partitions(admin, [topics.events, topics.runs]))
        groups = [args.group] if args.group else group_ids(admin)
        committed = {g: c for g in groups if (c := {k: v for k, v in committed_offsets(admin, g).items()
                                                     if k in marks})}
        print(format_lag(lag_rows(committed, marks)))
    finally:
        reader.close()
    return 0


def _dlq(args: argparse.Namespace, cfg: AgentConfig) -> int:
    from .admin import format_dead_letter, recent_dead_letters, topic_partitions, watermarks

    admin, reader, topics = _admin_and_reader(cfg)
    try:
        msgs = recent_dead_letters(reader, watermarks(reader, topic_partitions(admin, [topics.dlq])), args.n)
    finally:
        reader.close()
    if not msgs:
        print(f"{topics.dlq} is empty.")
    for m in msgs:
        print(format_dead_letter(m))
    return 0


def _trace_writer(args: argparse.Namespace, topics: Topics) -> tuple[Any, list[str], Callable[[], None] | None]:
    from .trace_writer import DEFAULT_DIR, TraceWriter

    return TraceWriter(Path(args.out) if args.out else DEFAULT_DIR), [topics.runs], None


def _eval_scorer(args: argparse.Namespace, topics: Topics) -> tuple[Any, list[str], Callable[[], None] | None]:
    from ..evals.cases import load_cases
    from .eval_scorer import DEFAULT_DIR, EvalScorer

    return EvalScorer(Path(args.out) if args.out else DEFAULT_DIR, load_cases()), [topics.runs], None


def _quota_tally(args: argparse.Namespace, topics: Topics) -> tuple[Any, list[str], Callable[[], None] | None]:
    from .quota_tally import QuotaTally

    # In-memory state: always rebuilt from offset 0 (agent.events keeps 35 days).
    args.from_beginning = True
    tally = QuotaTally()
    return tally, [topics.events], lambda: print(tally.summary())


# name -> builder(args, topics) -> (handler, topics to read, called once at the end or None)
CONSUMERS: dict[str, Callable[..., tuple[Any, list[str], Callable[[], None] | None]]] = {
    "trace-writer": _trace_writer,
    "eval-scorer": _eval_scorer,
    "quota-tally": _quota_tally,
}


def _consume(args: argparse.Namespace, cfg: AgentConfig) -> int:
    from .consumer import ConsumerLoop, make_consumer, make_dlq_producer

    bootstrap, topics = _bootstrap(cfg), Topics(cfg.kafka_topic_prefix)
    handler, read, finish = CONSUMERS[args.consumer](args, topics)
    group = args.group or args.consumer
    loop = ConsumerLoop(make_consumer(bootstrap, group), read, handler, group,
                        make_dlq_producer(bootstrap), topics.dlq, from_beginning=args.from_beginning)
    print(f"{args.consumer}: group {group}, reading {', '.join(read)}"
          + (" from offset 0" if args.from_beginning else "") + ". Ctrl+C to stop.")
    try:
        loop.run(idle_s=args.until_idle)
    except KeyboardInterrupt:
        pass
    if finish:
        finish()
    st = loop.stats
    print(f"{args.consumer}: handled {st.handled}, dead-lettered {st.dead_lettered}, errors {st.errors}")
    return 0


def _tail(args: argparse.Namespace, cfg: AgentConfig) -> int:
    import uuid

    from .consumer import ConsumerLoop, make_consumer
    from .tail import Tail

    bootstrap, topics = _bootstrap(cfg), Topics(cfg.kafka_topic_prefix)
    group = f"tail-{uuid.uuid4().hex[:8]}"  # throwaway group, never committed
    consumer = make_consumer(bootstrap, group, "earliest" if args.from_beginning else "latest")
    loop = ConsumerLoop(consumer, [topics.events, topics.runs], Tail(args.run_id), group, commit=False)
    print(f"Tailing {topics.events} and {topics.runs}" + (" from the beginning" if args.from_beginning else "")
          + ". Ctrl+C to stop.")
    try:
        loop.run(idle_s=args.until_idle)
    except KeyboardInterrupt:
        pass
    return 0


def add_parsers(sub: argparse._SubParsersAction) -> None:
    k = sub.add_parser("kafka", help="optional event stream: topics and operations (docs/kafka.md)")
    ks = k.add_subparsers(dest="kafka_cmd", required=True)
    ks.add_parser("init", help="create the topics (idempotent)").set_defaults(kafka_fn=_init)
    ks.add_parser("status", help="topics and their offsets").set_defaults(kafka_fn=_status)
    lg = ks.add_parser("lag", help="consumer lag per group and partition")
    lg.add_argument("--group", help="only this group")
    lg.set_defaults(kafka_fn=_lag)
    dq = ks.add_parser("dlq", help="recent dead letters")
    dq.add_argument("-n", type=int, default=10, help="per partition (default 10)")
    dq.set_defaults(kafka_fn=_dlq)
    c = ks.add_parser("consume", help="run a consumer group")
    c.add_argument("consumer", choices=sorted(CONSUMERS))
    c.add_argument("--group", help="consumer group id (default: the consumer's name)")
    c.add_argument("--from-beginning", action="store_true", help="re-read every partition from offset 0")
    c.add_argument("--until-idle", type=float, metavar="SECONDS", help="exit after this long with no messages")
    c.add_argument("--out", help="output directory (trace-writer, eval-scorer)")
    c.set_defaults(kafka_fn=_consume)

    e = sub.add_parser("events", help="watch the agent event stream (needs KAFKA_BOOTSTRAP)")
    es = e.add_subparsers(dest="events_cmd", required=True)
    t = es.add_parser("tail", help="pretty-print events as they arrive")
    t.add_argument("--run-id", help="only this run (a prefix is enough)")
    t.add_argument("--from-beginning", action="store_true", help="start from the oldest retained event")
    t.add_argument("--until-idle", type=float, metavar="SECONDS", help="exit after this long with no messages")
    t.set_defaults(kafka_fn=_tail)


def run(args: argparse.Namespace) -> int:
    cfg = AgentConfig.load()
    try:
        return args.kafka_fn(args, cfg)
    except KafkaUnavailable as exc:
        print(f"error: {exc}")
        return 2
