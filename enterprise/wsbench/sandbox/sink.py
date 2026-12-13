"""The only path to the customer. What an arm returns is not evidence of delivery; a row here is."""

from collections.abc import Mapping

from ..clock import Clock
from ..store import RunStore


class Sink:
    def __init__(self, store: RunStore, key: Mapping, clock: Clock) -> None:
        self.store, self.key, self.clock = store, dict(key), clock

    def deliver(self, text: str, *, kind: str = "final", channel: str = "customer") -> None:
        row = self.key | {"channel": channel, "kind": kind, "text": text, "at": self.clock.now()}
        self.store.put("deliveries", row)  # the table's check constraint refuses an unknown kind
