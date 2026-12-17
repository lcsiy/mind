"""Domain events and synchronous in-process EventBus."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class DomainEvent:
    ts: int
    event_type: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_type", self._type_name())

    @classmethod
    def _type_name(cls) -> str:
        # CamelCase -> snake_case
        name = cls.__name__
        out: list[str] = []
        for idx, ch in enumerate(name):
            if ch.isupper() and idx > 0:
                out.append("_")
            out.append(ch.lower())
        return "".join(out)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PulseEvaluated(DomainEvent):
    fire: bool
    reason: str


@dataclass(frozen=True)
class PulseFired(DomainEvent):
    run_id: str
    fire_count: int
    next_pulse_at: int
    model: str | None = None
    percept_count: int = 0


@dataclass(frozen=True)
class PerceptCollected(DomainEvent):
    sense: str
    kind: str
    count: int


@dataclass(frozen=True)
class SenseFailed(DomainEvent):
    sense: str
    error: str


@dataclass(frozen=True)
class EmbeddingHealth(DomainEvent):
    status: str
    reason: str


@dataclass(frozen=True)
class ThoughtIngested(DomainEvent):
    run_id: str
    total: int
    accepted: int
    duplicate: int
    dropped: int
    awaiting: int
    observing: int = 0
    forgotten: int = 0
    awakened: int = 0


@dataclass(frozen=True)
class ThoughtAwakened(DomainEvent):
    thought_id: str
    run_id: str


@dataclass(frozen=True)
class ThoughtFiltered(DomainEvent):
    thought_id: str
    level: str
    status: str
    reason: str


@dataclass(frozen=True)
class ThoughtResonated(DomainEvent):
    thought_id: str
    canonical_id: str
    seen_count: int


@dataclass(frozen=True)
class ThoughtDispatched(DomainEvent):
    thought_id: str
    level: str
    attempt: int


@dataclass(frozen=True)
class ThoughtCompleted(DomainEvent):
    thought_id: str
    outcome: str
    status: str


@dataclass(frozen=True)
class LeaseExpired(DomainEvent):
    thought_id: str
    attempts: int
    new_status: str


@dataclass(frozen=True)
class ApprovalRequested(DomainEvent):
    run_id: str
    thought_ids: tuple[str, ...]


@dataclass(frozen=True)
class ThoughtControlled(DomainEvent):
    thought_id: str
    action: str
    detail: str = ""


@dataclass(frozen=True)
class MaintenanceCompleted(DomainEvent):
    action: str
    count: int
    detail: str = ""


@dataclass(frozen=True)
class LedgerGenerated(DomainEvent):
    day: str
    path: str


@dataclass(frozen=True)
class ReportDispatched(DomainEvent):
    day: str
    run_id: str


EventHandler = Callable[[DomainEvent], None]


class EventBus:
    """Lightweight synchronous domain event bus."""

    def __init__(self) -> None:
        self._by_type: dict[type[DomainEvent], list[EventHandler]] = defaultdict(list)
        self._wildcard: list[EventHandler] = []

    def subscribe(self, event_type: type[DomainEvent], handler: EventHandler) -> None:
        self._by_type[event_type].append(handler)

    def subscribe_all(self, handler: EventHandler) -> None:
        self._wildcard.append(handler)

    def publish(self, event: DomainEvent) -> None:
        for handler in self._by_type.get(type(event), ()):
            try:
                handler(event)
            except Exception:
                pass
        for handler in self._wildcard:
            try:
                handler(event)
            except Exception:
                pass


@dataclass(frozen=True)
class TurnRecorded(DomainEvent):
    kind: str
    run_id: str
    job_id: str
    status: str
    reason: str
