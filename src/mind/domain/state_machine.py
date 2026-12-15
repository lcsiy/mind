"""Explicit state machine for Thought lifecycle transitions."""
from __future__ import annotations

from mind.domain.models import Thought, ThoughtStatus

RESOLVED_STATUSES: frozenset[ThoughtStatus] = frozenset({
    ThoughtStatus.DONE,
    ThoughtStatus.DROPPED,
    ThoughtStatus.EXPIRED,
    ThoughtStatus.DUPLICATE,
})

ALLOWED_TRANSITIONS: dict[ThoughtStatus, frozenset[ThoughtStatus]] = {
    ThoughtStatus.DORMANT: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.DROPPED,
        ThoughtStatus.EXPIRED,
    }),
    ThoughtStatus.OBSERVING: frozenset({
        ThoughtStatus.DUPLICATE,
        ThoughtStatus.DROPPED,
        ThoughtStatus.EXPIRED,
    }),
    ThoughtStatus.PENDING: frozenset({
        ThoughtStatus.DORMANT,
        ThoughtStatus.EXECUTING,
        ThoughtStatus.AWAITING,
        ThoughtStatus.DONE,
        ThoughtStatus.DUPLICATE,
        ThoughtStatus.DROPPED,
        ThoughtStatus.EXPIRED,
    }),
    ThoughtStatus.AWAITING: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.DONE,
        ThoughtStatus.DROPPED,
        ThoughtStatus.EXPIRED,
    }),
    ThoughtStatus.EXECUTING: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.AWAITING,
        ThoughtStatus.DONE,
        ThoughtStatus.DROPPED,
        ThoughtStatus.EXPIRED,
    }),
    ThoughtStatus.DONE: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.AWAITING,
        ThoughtStatus.DROPPED,
    }),
    ThoughtStatus.DROPPED: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.AWAITING,
    }),
    ThoughtStatus.EXPIRED: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.AWAITING,
    }),
    ThoughtStatus.DUPLICATE: frozenset({
        ThoughtStatus.PENDING,
        ThoughtStatus.AWAITING,
        ThoughtStatus.DROPPED,
    }),
}


class InvalidStateTransition(ValueError):
    """Raised when attempting an illegal ThoughtStatus transition."""


def transition(
    thought: Thought,
    target: ThoughtStatus,
    now_ms: int,
    reason: str = "",
) -> bool:
    """Transition `thought` to `target` if valid; returns True if anything changed."""
    if thought.status == target:
        if reason and thought.status_reason != reason:
            thought.status_reason = reason
            thought.updated_at = now_ms
            return True
        return False

    allowed = ALLOWED_TRANSITIONS.get(thought.status, frozenset())
    if target not in allowed:
        raise InvalidStateTransition(
            f"illegal transition {thought.status.value} -> {target.value} for {thought.id}"
        )

    thought.status = target
    thought.updated_at = now_ms
    thought.status_reason = reason
    if target != ThoughtStatus.EXECUTING:
        thought.lease_until = 0
    if target == ThoughtStatus.DONE:
        thought.done_at = now_ms
    return True
