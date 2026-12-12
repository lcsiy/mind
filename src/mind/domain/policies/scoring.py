"""Explainable deterministic scoring strategy for thought prioritization."""
from __future__ import annotations

import hashlib

from mind.domain.models import Level, Thought
from mind.domain.policies.filters import DEFAULT_TTL_HOURS

URGENT_KEYWORDS = ("今天", "今晚", "马上", "截止", "到期", "尽快", "立刻")


class DefaultScoringStrategy:
    """Computes priority from level base, freshness, resonance, urgency, and percept signal."""

    def __init__(self, ttl_hours: dict[Level, int] | None = None) -> None:
        self.ttl_hours = ttl_hours or DEFAULT_TTL_HOURS

    def score(self, thought: Thought, now_ms: int) -> float:
        base = {
            Level.L0: 30.0,
            Level.L1: 20.0,
            Level.L2: 10.0,
            Level.L3: 0.0,
        }.get(thought.level, 10.0)

        age_h = max(0.0, (now_ms - thought.created_at) / 3_600_000)
        ttl_h = max(1.0, float(self.ttl_hours.get(thought.level, 336)))
        fresh = max(0.0, 1.0 - age_h / ttl_h) * 20.0

        seen = max(1, thought.seen_count)
        resonance = min(seen - 1, 5) * 6.0

        urgent = 8.0 if any(k in thought.content for k in URGENT_KEYWORDS) else 0.0
        percept_bonus = 3.0 if thought.percept_ids else 0.0
        jitter = int(hashlib.sha1(thought.id.encode("utf-8")).hexdigest()[:4], 16) % 5

        return base + fresh + resonance + urgent + percept_bonus + jitter
