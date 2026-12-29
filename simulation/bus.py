"""In-memory subscriber bus for synthetic events.

No sockets, real CAN, threads or external services are used. Each topic keeps
subscribers in registration order; subscriber exceptions are captured in a
returned report and the bus failure log so failures are visible without
stopping later subscribers.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Subscription:
    """Handle for one topic subscription."""

    id: int
    topic: str
    callback: Callable[[Any], None]
    active: bool = True


@dataclass(frozen=True)
class SubscriberFailure:
    """Visible record of a subscriber callback failure."""

    topic: str
    subscriber_id: int
    error: str


@dataclass(frozen=True)
class PublishReport:
    """Result of one deterministic publish operation."""

    topic: str
    event: Any
    delivered: tuple[int, ...]
    failures: tuple[SubscriberFailure, ...]


class SubscriberBus:
    """Deterministic in-memory publish/subscribe bus."""

    def __init__(self) -> None:
        self._next_id = 1
        self._subscriptions: dict[str, list[Subscription]] = {}
        self._failure_log: list[SubscriberFailure] = []

    @property
    def failure_log(self) -> tuple[SubscriberFailure, ...]:
        """All recorded subscriber failures in occurrence order."""
        return tuple(self._failure_log)

    def subscribe(self, topic: str, callback: Callable[[Any], None]) -> Subscription:
        """Register a callback for a non-empty topic and return its handle."""
        if not isinstance(topic, str) or not topic:
            raise ValueError("topic must be a non-empty string")
        if not callable(callback):
            raise ValueError("callback must be callable")
        subscription = Subscription(self._next_id, topic, callback)
        self._next_id += 1
        self._subscriptions.setdefault(topic, []).append(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> bool:
        """Remove a subscription; returns False if invalid or already inactive."""
        if not isinstance(subscription, Subscription):
            raise ValueError("subscription must be a Subscription")
        bucket = self._subscriptions.get(subscription.topic, [])
        if subscription in bucket:
            bucket.remove(subscription)
            subscription.active = False
            return True
        subscription.active = False
        return False

    def subscriber_count(self, topic: str) -> int:
        """Number of active subscribers currently registered for a topic."""
        return len([s for s in self._subscriptions.get(topic, []) if s.active])

    def publish(self, topic: str, event: Any) -> PublishReport:
        """Deliver an event to a stable snapshot of active topic subscribers.

        If a subscriber raises ``Exception``, the failure is recorded and the
        remaining subscribers still run. Subscriptions removed before their turn
        are not called in the current publish.
        """
        if not isinstance(topic, str) or not topic:
            raise ValueError("topic must be a non-empty string")
        snapshot = tuple(self._subscriptions.get(topic, []))
        delivered: list[int] = []
        failures: list[SubscriberFailure] = []
        for subscription in snapshot:
            if not subscription.active:
                continue
            try:
                subscription.callback(event)
            except Exception as exc:  # visible failure; keep other subscribers running
                failure = SubscriberFailure(
                    topic=topic,
                    subscriber_id=subscription.id,
                    error=f"{type(exc).__name__}: {exc}",
                )
                failures.append(failure)
                self._failure_log.append(failure)
            else:
                delivered.append(subscription.id)
        return PublishReport(
            topic=topic,
            event=event,
            delivered=tuple(delivered),
            failures=tuple(failures),
        )
