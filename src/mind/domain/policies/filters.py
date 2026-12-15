"""Chain-of-Responsibility filtering pipeline for cheap thoughts."""
from __future__ import annotations

import random
from dataclasses import dataclass

from mind.domain.models import FilterDecision, Level, Thought, ThoughtStatus
from mind.domain.policies.funnel import DEFAULT_FUNNEL, FunnelPolicy
from mind.domain.policies.intent import ActionScope
from mind.domain.ports import SimilarityEngine, ThoughtFilter, ThoughtRepository
from mind.domain.state_machine import transition

DEFAULT_TTL_HOURS: dict[Level, int] = {
    Level.L0: 24,
    Level.L1: 14 * 24,
    Level.L2: 30 * 24,
    Level.L3: 30 * 24,
}


def ttl_ms(level: Level, ttl_hours: dict[Level, int] | None = None) -> int:
    hours = (ttl_hours or DEFAULT_TTL_HOURS).get(level, 14 * 24)
    return int(hours * 3600 * 1000)


class RedlineFilter:
    """L3 thoughts never execute autonomously."""

    def evaluate(
        self,
        thought: Thought,
        candidates: list[Thought],
        now_ms: int,
    ) -> FilterDecision | None:
        if thought.level == Level.L3:
            return FilterDecision(
                target_status=ThoughtStatus.DROPPED,
                reason="L3 永不自主执行",
                stop=True,
            )
        return None


class ApprovalGateFilter:
    """Unapproved L2 thoughts enter AWAITING for explicit owner confirmation."""

    def evaluate(
        self,
        thought: Thought,
        candidates: list[Thought],
        now_ms: int,
    ) -> FilterDecision | None:
        if thought.level == Level.L2 and not thought.approved:
            return FilterDecision(
                target_status=ThoughtStatus.AWAITING,
                reason="L2 待批准",
                stop=True,
            )
        return None


class ResonanceFilter:
    """Deduplicates semantically similar thoughts and boosts canonical seen_count."""

    def __init__(
        self,
        similarity: SimilarityEngine,
        threshold: float = 0.88,
        repo: ThoughtRepository | None = None,
    ) -> None:
        self.similarity = similarity
        self.threshold = threshold
        self.repo = repo
        self._mem_vecs: dict[str, list[float]] = {}

    def _get_vec(self, thought: Thought, now_ms: int) -> list[float] | None:
        if thought.id in self._mem_vecs:
            return self._mem_vecs[thought.id]
        if self.repo is not None:
            vec = self.repo.get_embedding(thought.id, model=self.similarity.model_name)
            if vec:
                self._mem_vecs[thought.id] = vec
                return vec
        vec = self.similarity.embed(thought.content)
        if vec:
            self._mem_vecs[thought.id] = vec
            if self.repo is not None:
                self.repo.save_embedding(thought.id, self.similarity.model_name, vec, now_ms)
        return vec

    def evaluate(
        self,
        thought: Thought,
        candidates: list[Thought],
        now_ms: int,
    ) -> FilterDecision | None:
        vec = self._get_vec(thought, now_ms)
        best: Thought | None = None
        best_score = 0.0
        scope = (
            ActionScope.extract(thought)
            if thought.level == Level.L1 and not thought.is_observation else None
        )
        for cand in candidates:
            if (
                cand.id == thought.id
                or cand.level != thought.level
                or cand.is_observation != thought.is_observation
            ):
                continue
            required = self.threshold
            if scope is not None:
                other = ActionScope.extract(cand)
                if scope.conflicts(other):
                    continue
                if not scope.anchored(other):
                    required = max(required, 0.90)
            cvec = self._get_vec(cand, now_ms) if vec else None
            sc = self.similarity.score(thought.content, cand.content, vec, cvec)
            if sc >= required and sc > best_score:
                best_score = sc
                best = cand
        if best is not None:
            return FilterDecision(
                target_status=ThoughtStatus.DUPLICATE,
                reason=f"共振 → {best.id}",
                canonical_id=best.id,
                stop=True,
            )
        return None


class ForgettingFilter:
    """Leave a non-executable trace when a new L1 is randomly forgotten."""

    def __init__(self, forget_prob_l1: float = 0.20) -> None:
        self.forget_prob_l1 = forget_prob_l1

    def evaluate(
        self,
        thought: Thought,
        candidates: list[Thought],
        now_ms: int,
    ) -> FilterDecision | None:
        if thought.level != Level.L1 or thought.is_observation:
            return None
        if self.forget_prob_l1 <= 0:
            return None
        rng = random.Random(thought.id)
        if rng.random() < self.forget_prob_l1:
            return FilterDecision(
                target_status=ThoughtStatus.DORMANT,
                reason="一闪而过",
                stop=True,
            )
        return None


class FilterPipeline:
    """Applies registered filters in order and returns mutated canonicals if resonated."""

    def __init__(self, filters: list[ThoughtFilter], funnel: FunnelPolicy = DEFAULT_FUNNEL) -> None:
        self.filters = list(filters)
        self.funnel = funnel

    def apply(
        self,
        thought: Thought,
        candidates: list[Thought],
        now_ms: int,
    ) -> tuple[FilterDecision | None, Thought | None]:
        for flt in self.filters:
            decision = flt.evaluate(thought, candidates, now_ms)
            if decision is None:
                continue
            transition(thought, decision.target_status, now_ms, decision.reason)
            touched_canonical: Thought | None = None
            if decision.canonical_id:
                thought.canonical_id = decision.canonical_id
                for cand in candidates:
                    if cand.id == decision.canonical_id:
                        if self.funnel.reinforce(cand, now_ms):
                            touched_canonical = cand
                        break
            if decision.stop:
                return decision, touched_canonical
        return None, None


@dataclass(frozen=True)
class ExpiryConfig:
    l0_max_age_min: int = 15
    funnel: FunnelPolicy = DEFAULT_FUNNEL


def evaluate_expiry(thoughts: list[Thought], now_ms: int, cfg: ExpiryConfig) -> list[Thought]:
    """Expire stale messages, idle interests, dormant traces and tasks past TTL."""
    changed: list[Thought] = []
    l0_cutoff = cfg.l0_max_age_min * 60_000
    for t in thoughts:
        if t.archived:
            continue
        if (
            t.status == ThoughtStatus.PENDING
            and t.level == Level.L0
            and l0_cutoff > 0
            and now_ms - t.created_at > l0_cutoff
        ):
            if transition(
                t,
                ThoughtStatus.EXPIRED,
                now_ms,
                f"L0 超时未发（>{cfg.l0_max_age_min}min）",
            ):
                changed.append(t)
            continue
        if t.status == ThoughtStatus.DORMANT and (
            cfg.funnel.is_stale(t, now_ms) or 0 < t.expires_at <= now_ms
        ):
            transition(t, ThoughtStatus.EXPIRED, now_ms, "休眠到期")
            changed.append(t)
            continue
        if cfg.funnel.is_stale(t, now_ms):
            if transition(t, ThoughtStatus.EXPIRED, now_ms, "闲置过期"):
                changed.append(t)
            continue
        if (
            t.status in (ThoughtStatus.PENDING, ThoughtStatus.AWAITING, ThoughtStatus.OBSERVING)
            and 0 < t.expires_at < now_ms
            and transition(t, ThoughtStatus.EXPIRED, now_ms, "超过 TTL")
        ):
            changed.append(t)
    return changed
