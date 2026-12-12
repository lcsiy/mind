"""Application service orchestrating internal and lightweight external senses."""
from __future__ import annotations

from dataclasses import dataclass

from mind.domain.events import EventBus, PerceptCollected, SenseFailed
from mind.domain.models import Percept, SenseContext, SenseKind
from mind.domain.policies.time_window import day_key
from mind.domain.ports import Clock, ConversationSource, PerceptRepository, StateRepository
from mind.application.sense_registry import SenseOutcome, SenseRegistry


@dataclass(frozen=True)
class PerceptionBundle:
    recent_chat_text: str
    memory_glimpse_text: str
    external_percepts: list[Percept]
    errors: dict[str, str]


class PerceptionService:
    def __init__(
        self,
        *,
        clock: Clock,
        registry: SenseRegistry,
        percepts: PerceptRepository,
        states: StateRepository,
        events: EventBus,
        conversation: ConversationSource,
        external_sample_prob: float = 0.50,
        max_external_per_pulse: int = 1,
        tz_offset_hours: int = 8,
    ) -> None:
        self.clock = clock
        self.registry = registry
        self.percepts = percepts
        self.states = states
        self.events = events
        self.conversation = conversation
        self.external_sample_prob = external_sample_prob
        self.max_external_per_pulse = max_external_per_pulse
        self.tz_offset_hours = tz_offset_hours

    def perceive(
        self,
        *,
        force_sense: str | None = None,
        include_internal: bool = True,
        now_ms: int | None = None,
    ) -> PerceptionBundle:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        control = self.states.load_control()
        last_active = int(self.conversation.get_last_owner_active_ms() or 0)
        ctx = SenseContext(
            now_ms=now,
            day=day_key(now, self.tz_offset_hours),
            direction=control.direction,
            last_owner_active_ms=last_active,
        )

        internal_outcomes: list[SenseOutcome] = (
            self.registry.collect_internal(ctx)
            if include_internal and force_sense is None
            else []
        )
        external_outcomes = self.registry.sample_external(
            ctx,
            self.states,
            sample_prob=self.external_sample_prob,
            max_count=self.max_external_per_pulse,
            force_sense=force_sense,
        )

        recent_chat_text = "（暂无近期对话记录）"
        memory_glimpse_text = ""
        ext_percepts: list[Percept] = []
        to_persist: list[Percept] = []
        errors: dict[str, str] = {}

        for out in [*internal_outcomes, *external_outcomes]:
            if out.error:
                errors[out.sense_name] = out.error
                self.events.publish(SenseFailed(ts=now, sense=out.sense_name, error=out.error))
                continue
            self.events.publish(
                PerceptCollected(
                    ts=now,
                    sense=out.sense_name,
                    kind=out.kind.value,
                    count=len(out.percepts),
                )
            )
            if out.sense_name == "recent_chat" and out.percepts:
                recent_chat_text = out.percepts[0].summary
            elif out.sense_name == "memory_glimpse" and out.percepts:
                memory_glimpse_text = out.percepts[0].summary
            elif out.kind == SenseKind.EXTERNAL or force_sense:
                ext_percepts.extend(out.percepts)
                to_persist.extend(out.percepts)

        self.percepts.prune_expired(now)
        if to_persist:
            self.percepts.save_many(to_persist)

        return PerceptionBundle(
            recent_chat_text=recent_chat_text,
            memory_glimpse_text=memory_glimpse_text,
            external_percepts=ext_percepts,
            errors=errors,
        )
