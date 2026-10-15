"""Optional Kafka event stream for agent runs (docs/kafka.md).

Off unless KAFKA_BOOTSTRAP is set. Importing this package never imports confluent_kafka; code that
needs the client calls `common.load_client()`, which raises KafkaUnavailable if the `kafka` extra
isn't installed. Scale is one user and a handful of runs a day: this shows the pattern (keys,
consumer groups, offsets, replay, DLQ), not throughput.
"""
