"""Evidence for autonomous action, independent of ranking and host availability."""

from __future__ import annotations

import math
from dataclasses import dataclass

from mind.domain.models import Level, Thought, ThoughtStatus
from mind.domain.state_machine import transition


@dataclass(frozen=True)
class FunnelPolicy:
    min_value: float = 0.5
    half_life_hours: float = 6.0
    idle_hours: float = 12.0
    resonance_gap_min: int = 15

    def __post_init__(self) -> None:
        if not math.isfinite(self.min_value) or self.min_value < 0:
            raise ValueError("l1_min_value must be finite and non-negative")
        for name, value in (
            ("l1_half_life_hours", self.half_life_hours),
            ("l1_idle_hours", self.idle_hours),
            ("resonance_gap_min", self.resonance_gap_min),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")

    @staticmethod
    def _age_hours(thought: Thought, now_ms: int) -> float:
        last = max(thought.last_seen_at, thought.created_at)
        if thought.feedback and thought.feedback[-1].get("vote") == "up":
            last = max(last, int(thought.feedback[-1].get("ts") or 0))
        return max(0, now_ms - last) / 3_600_000

    def is_stale(self, thought: Thought, now_ms: int) -> bool:
        if thought.status == ThoughtStatus.DORMANT:
            # Votes and short-interval echoes do not extend a forgotten trace.
            return now_ms - thought.created_at >= self.idle_hours * 3_600_000
        return (
            thought.level == Level.L1
            and thought.status in (ThoughtStatus.PENDING, ThoughtStatus.OBSERVING)
            and not thought.attempts
            and self._age_hours(thought, now_ms) >= self.idle_hours
        )

    def reinforce(self, thought: Thought, now_ms: int) -> bool:
        """Exact and semantic repeats must use the same evidence clock."""
        dormant = thought.status == ThoughtStatus.DORMANT
        if dormant and (
            thought.level != Level.L1
            or thought.is_observation
            or thought.archived
            or thought.attempts
            or 0 < thought.expires_at <= now_ms
            or (thought.feedback and thought.feedback[-1].get("vote") == "down")
        ):
            return False
        if thought.level == Level.L1:
            if now_ms - thought.last_seen_at < self.resonance_gap_min * 60_000:
                return False
            if self.is_stale(thought, now_ms):
                return False
        if dormant:
            transition(thought, ThoughtStatus.PENDING, now_ms, "独立复现，重新唤起")
        thought.seen_count += 1
        thought.last_seen_at = now_ms
        thought.updated_at = now_ms
        return True

    def value(self, thought: Thought, now_ms: int) -> float:
        evidence = min(3, max(0, thought.seen_count - 1))
        if thought.feedback and thought.feedback[-1].get("vote") == "up":
            evidence += 2
        return evidence * 2 ** (-self._age_hours(thought, now_ms) / self.half_life_hours)

    def hold_reason(self, thought: Thought, now_ms: int) -> str | None:
        """Called for pending L1s only. Retries have already passed the value gate."""
        if self.is_stale(thought, now_ms):
            return "l1_stale"
        if thought.feedback and thought.feedback[-1].get("vote") == "down":
            return "l1_negative_feedback"
        if not thought.attempts and self.value(thought, now_ms) < self.min_value:
            return "l1_low_value"
        return None


DEFAULT_FUNNEL = FunnelPolicy()
