"""Domain entities, value objects, enums, and pure identity helpers."""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypeGuard


class Level(StrEnum):
    L0 = "L0"  # Immediate message to owner
    L1 = "L1"  # Low-cost safe autonomous action in workspace
    L2 = "L2"  # Requires explicit owner approval before execution
    L3 = "L3"  # Never execute autonomously (audit/drop)


class ThoughtStatus(StrEnum):
    OBSERVING = "observing"
    DORMANT = "dormant"
    PENDING = "pending"
    EXECUTING = "executing"
    DONE = "done"
    AWAITING = "awaiting"
    DUPLICATE = "duplicate"
    DROPPED = "dropped"
    EXPIRED = "expired"


class Outcome(StrEnum):
    DONE = "done"
    BLOCKED = "blocked"
    FAILED = "failed"


class SenseKind(StrEnum):
    INTERNAL = "internal"
    EXTERNAL = "external"


def valid_embedding(vector: object) -> TypeGuard[list[float]]:
    """Check both cached vectors and incoming responses before cosine comparison."""
    if not isinstance(vector, list) or not vector:
        return False
    try:
        if not all(type(v) in (int, float) and math.isfinite(v) for v in vector):
            return False
        return 0 < sum(float(v) ** 2 for v in vector) < math.inf
    except OverflowError:
        return False


def normalize_text(text: str) -> str:
    """Normalize text for deterministic IDs and deduplication."""
    normalized = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", normalized).strip()


def make_thought_id(date: str, content: str) -> str:
    """Stable 12-char hex ID from (date, normalized content)."""
    payload = f"{date}\n{normalize_text(content)}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


def make_percept_id(sense: str, summary: str, observed_at: int) -> str:
    """Deterministic 12-char ID for a lightweight world percept."""
    payload = f"{sense}\n{observed_at}\n{normalize_text(summary)}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


@dataclass(frozen=True)
class RawThought:
    """Candidate thought emitted by an ideation turn before filtering."""

    level: Level
    content: str
    source: str = ""
    percept_ids: tuple[str, ...] = ()
    observation: bool = False


@dataclass(frozen=True)
class Percept:
    """Lightweight world/internal perception signal."""

    id: str
    sense: str
    kind: SenseKind
    summary: str
    observed_at: int
    expires_at: int
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Thought:
    """Aggregate root representing one idea through the cognitive funnel."""

    id: str
    date: str
    level: Level
    content: str
    source: str
    status: ThoughtStatus
    created_at: int
    updated_at: int
    last_seen_at: int
    expires_at: int
    seen_count: int = 1
    canonical_id: str | None = None
    attempts: int = 0
    lease_until: int = 0
    last_attempt_at: int = 0
    approved: bool = False
    notified: bool = False
    notified_at: int = 0
    status_reason: str = ""
    result_path: str | None = None
    result_sig: str | None = None
    result_attempt: int = -1
    done_at: int | None = None
    archived: bool = False
    archived_at: int = 0
    auto_swept: bool = False
    percept_ids: tuple[str, ...] = ()
    feedback: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_observation(self) -> bool:
        # The ID namespace survives a transition to expired, dropped or duplicate.
        return self.status == ThoughtStatus.OBSERVING or self.id.startswith("obs-")


@dataclass(frozen=True)
class ExecutionResult:
    """Parsed execution outcome artifact."""

    thought_id: str
    outcome: Outcome
    summary: str = ""
    artifacts: tuple[str, ...] = ()
    message_id: str | None = None
    raw_path: str = ""
    sig: str = ""


@dataclass
class ControlState:
    """Owner-facing runtime controls."""

    paused: bool = False
    direction: str = ""
    updated_at: int = 0


@dataclass
class RhythmState:
    """Ideation pulse scheduler state."""

    day: str = ""
    fire_count: int = 0
    next_pulse_at: int = 0
    last_pulse_at: int = 0
    last_sweep_day: str = ""
    synced_model: str = ""


@dataclass
class DispatchState:
    """Daily execution rate-limiting and dedupe state."""

    day: str = ""
    exec_count: int = 0
    l0_count: int = 0
    task_count: int = 0
    last_l0_at: int = 0
    last_task_at: int = 0
    last_exec_at: int = 0
    recent_executed: list[dict[str, Any]] = field(default_factory=list)
    updated_at: int = 0
    l1_count: int = 0


@dataclass(frozen=True)
class FilterDecision:
    """Result returned by a filter in the ideation funnel."""

    target_status: ThoughtStatus
    reason: str = ""
    canonical_id: str | None = None
    stop: bool = False


@dataclass(frozen=True)
class SenseContext:
    """Context passed to Sense plugins during perception."""

    now_ms: int
    day: str
    direction: str = ""
    last_owner_active_ms: int = 0


@dataclass(frozen=True)
class DeliveryResult:
    """Structured result from sending a message through a Notifier port."""

    ok: bool
    channel: str = ""
    message_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    dry_run: bool = False


@dataclass(frozen=True)
class PromptIdentity:
    """Host-neutral identity metadata substituted into cognitive prompt templates."""

    owner_name: str = "Owner"
    agent_name: str = "Assistant"
    owner_id: str = ""
    channel: str = "direct_message"
