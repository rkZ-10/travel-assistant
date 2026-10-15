"""In-memory stand-ins for confluent_kafka's Producer and Consumer, so tests never need a broker."""
from __future__ import annotations

from typing import Any


class FakeProducer:
    """capacity: like queue.buffering.max.messages (BufferError when full). fail: raise on produce."""

    def __init__(self, capacity: int = 1000, fail: Exception | None = None, deliver: bool = True) -> None:
        self.capacity, self.fail, self.deliver = capacity, fail, deliver
        self.queue: list[tuple[Any, ...]] = []
        self.sent: list[tuple[Any, ...]] = []
        self.polls = self.purged = 0

    def produce(self, topic, key=None, value=None, on_delivery=None, headers=None):
        if self.fail:
            raise self.fail
        if len(self.queue) >= self.capacity:
            raise BufferError("Local: Queue full")
        self.queue.append((topic, key, value, on_delivery, headers))

    def poll(self, _timeout=None):
        self.polls += 1
        if self.deliver:
            for topic, key, value, cb, headers in self.queue:
                self.sent.append((topic, key, value) if headers is None else (topic, key, value, headers))
                if cb:
                    cb(None, None)
            self.queue.clear()
        return 0

    def flush(self, _timeout=None):
        self.poll(0)
        return len(self.queue)

    def purge(self):
        self.purged += len(self.queue)
        self.queue.clear()


class FakeError:
    def __init__(self, text="boom"):
        self.text = text

    def __str__(self):
        return self.text


class FakeMessage:
    def __init__(self, topic, partition, offset, key, value, headers=None, error=None):
        self._t, self._p, self._o, self._k, self._v, self._h, self._e = (
            topic, partition, offset, key, value, headers, error)

    def topic(self):
        return self._t

    def partition(self):
        return self._p

    def offset(self):
        return self._o

    def key(self):
        return self._k

    def value(self):
        return self._v

    def headers(self):
        return self._h

    def error(self):
        return self._e


class FakeConsumer:
    """Serves a fixed list of messages, then None. Records commits (enable.auto.commit=false)."""

    def __init__(self, messages: list[FakeMessage]) -> None:
        self.messages = list(messages)
        self.pos = 0
        self.committed: list[tuple[str, int, int]] = []
        self.closed = False

    def subscribe(self, topics, on_assign=None):
        self.topics = topics

    def poll(self, _timeout=None):
        if self.pos >= len(self.messages):
            return None
        msg = self.messages[self.pos]
        self.pos += 1
        return msg

    def commit(self, message=None, asynchronous=True):
        self.committed.append((message.topic(), message.partition(), message.offset() + 1))

    def close(self):
        self.closed = True
