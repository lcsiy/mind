"""Registry & cooldown/sampling coordinator for pluggable Sense plugins."""
from __future__ import annotations

import random
from dataclasses import dataclass

from mind.domain.models import Percept, SenseContext, SenseKind
from mind.domain.ports import Sense, StateRepository


@dataclass(frozen=True)
class SenseOutcome:
    sense_name: str
    kind: SenseKind
    percepts: list[Percept]
    error: str | None = None


class SenseRegistry:
    def __init__(self, rng: random.Random | None = None) -> None:
        self._senses: dict[str, Sense] = {}
        self._rng = rng or random.Random()

    def register(self, sense: Sense) -> None:
        self._senses[sense.name] = sense

    def list_senses(self) -> list[Sense]:
        return list(self._senses.values())

    def get(self, name: str) -> Sense | None:
        return self._senses.get(name)

    def collect_one(self, sense: Sense, ctx: SenseContext) -> SenseOutcome:
        try:
            items = list(sense.perceive(ctx))
            return SenseOutcome(sense_name=sense.name, kind=sense.kind, percepts=items)
        except Exception as exc:
            return SenseOutcome(
                sense_name=sense.name,
                kind=sense.kind,
                percepts=[],
                error=str(exc),
            )

    def collect_internal(self, ctx: SenseContext) -> list[SenseOutcome]:
        outcomes: list[SenseOutcome] = []
        for sense in self._senses.values():
            if not sense.enabled or sense.kind != SenseKind.INTERNAL:
                continue
            outcomes.append(self.collect_one(sense, ctx))
        return outcomes

    def sample_external(
        self,
        ctx: SenseContext,
        state_repo: StateRepository,
        *,
        sample_prob: float = 0.5,
        max_count: int = 1,
        force_sense: str | None = None,
    ) -> list[SenseOutcome]:
        if force_sense:
            target = self._senses.get(force_sense)
            if not target:
                return [
                    SenseOutcome(
                        sense_name=force_sense,
                        kind=SenseKind.EXTERNAL,
                        percepts=[],
                        error=f"unknown sense: {force_sense}",
                    )
                ]
            outcome = self.collect_one(target, ctx)
            if outcome.error is None:
                self._mark_ran(state_repo, target.name, ctx.now_ms)
            return [outcome]

        if max_count <= 0 or sample_prob <= 0:
            return []
        if self._rng.random() >= sample_prob:
            return []

        cooldowns = state_repo.get_json("sense_cooldowns", {})
        eligible: list[Sense] = []
        for sense in self._senses.values():
            if not sense.enabled or sense.kind != SenseKind.EXTERNAL or sense.weight <= 0:
                continue
            last_ms = int(cooldowns.get(sense.name) or 0)
            if sense.cooldown_ms > 0 and last_ms > 0 and ctx.now_ms - last_ms < sense.cooldown_ms:
                continue
            eligible.append(sense)

        if not eligible:
            return []

        picked: list[Sense] = []
        pool = list(eligible)
        for _ in range(min(max_count, len(pool))):
            weights = [max(0.01, s.weight) for s in pool]
            chosen = self._rng.choices(pool, weights=weights, k=1)[0]
            picked.append(chosen)
            pool.remove(chosen)

        outcomes: list[SenseOutcome] = []
        for sense in picked:
            outcome = self.collect_one(sense, ctx)
            outcomes.append(outcome)
            if outcome.error is None:
                self._mark_ran(state_repo, sense.name, ctx.now_ms)
        return outcomes

    @staticmethod
    def _mark_ran(state_repo: StateRepository, name: str, now_ms: int) -> None:
        cooldowns = state_repo.get_json("sense_cooldowns", {})
        cooldowns[name] = now_ms
        state_repo.set_json("sense_cooldowns", cooldowns)
