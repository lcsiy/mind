"""Dispatch policy selecting the next eligible thought for execution."""
from __future__ import annotations

from dataclasses import dataclass

from mind.domain.models import (
    ControlState,
    DispatchState,
    Level,
    Thought,
    ThoughtStatus,
    normalize_text,
)
from mind.domain.policies.funnel import DEFAULT_FUNNEL, FunnelPolicy
from mind.domain.policies.time_window import TimeWindow
from mind.domain.ports import ScoringStrategy


@dataclass(frozen=True)
class DispatchConfig:
    window_start: str = "09:00"
    window_end: str = "23:30"
    l0_gap_min: int = 10
    l0_owner_cooldown_min: int = 10
    task_gap_min: int = 45
    lease_min: int = 30
    max_attempts: int = 2
    recent_dedupe_days: int = 3
    max_active_pending: int = 200
    tz_offset_hours: int = 8
    max_l1_per_day: int = 4
    l0_max_age_min: int = 15

    def __post_init__(self) -> None:
        if self.max_l1_per_day < 0:
            raise ValueError("max_l1_per_day must be non-negative")


@dataclass(frozen=True)
class DispatchDecision:
    fire: bool
    reason: str
    thought: Thought | None = None


class DispatchPolicy:
    def __init__(
        self, cfg: DispatchConfig, scoring: ScoringStrategy, funnel: FunnelPolicy = DEFAULT_FUNNEL,
    ) -> None:
        self.cfg = cfg
        self.scoring = scoring
        self.funnel = funnel
        self.window = TimeWindow(cfg.window_start, cfg.window_end, cfg.tz_offset_hours)

    def snapshot(self, active: list[Thought], state: DispatchState, now_ms: int) -> dict:
        """Describe value eligibility separately from availability of a time slot."""
        rows = []
        held = 0
        for t in active:
            if t.level != Level.L1 or t.status != ThoughtStatus.PENDING or t.archived or t.is_observation:
                continue
            reason = self.funnel.hold_reason(t, now_ms)
            if t.expires_at and now_ms > t.expires_at:
                reason = "expired"
            if t.attempts >= self.cfg.max_attempts:
                reason = "attempt_limit"
            held += int(reason is not None)
            rows.append({
                "id": t.id,
                "value": round(self.funnel.value(t, now_ms), 4),
                "reason": reason or ("retry" if t.attempts else "qualified"),
            })
        limit = self.cfg.max_l1_per_day
        return {
            "observing": sum(t.status == ThoughtStatus.OBSERVING for t in active),
            "dormant": sum(t.status == ThoughtStatus.DORMANT for t in active),
            "held": held,
            "qualified": len(rows) - held,
            "min_value": self.funnel.min_value,
            "l1_used": state.l1_count,
            "l1_limit": limit,
            "l1_remaining": max(0, limit - state.l1_count) if limit else None,
            "candidates": rows,
        }

    def select(
        self,
        now_ms: int,
        control: ControlState,
        dispatch_state: DispatchState,
        active_thoughts: list[Thought],
        last_owner_active_ms: int,
    ) -> DispatchDecision:
        if control.paused:
            return DispatchDecision(fire=False, reason="paused")

        if not self.window.contains(now_ms):
            return DispatchDecision(fire=False, reason="outside_exec_window")

        recent_norms = {
            normalize_text(str(item.get("text", "")))
            for item in dispatch_state.recent_executed
            if isinstance(item, dict)
        }

        l0_gap_ms = self.cfg.l0_gap_min * 60_000
        l0_cd_ms = self.cfg.l0_owner_cooldown_min * 60_000
        task_gap_ms = self.cfg.task_gap_min * 60_000

        activity_recent = (
            l0_cd_ms > 0
            and last_owner_active_ms > 0
            and now_ms - last_owner_active_ms < l0_cd_ms
        )

        blocked_reasons: set[str] = set()
        candidates: list[Thought] = []

        for t in active_thoughts:
            if t.archived or t.status != ThoughtStatus.PENDING or t.is_observation:
                continue
            if t.level == Level.L3:
                continue
            max_att = 1 if t.level == Level.L0 else self.cfg.max_attempts
            if t.attempts >= max_att:
                continue
            if t.expires_at > 0 and now_ms > t.expires_at:
                continue
            if t.level == Level.L2 and not t.approved:
                continue
            # Deduplicate repeated wording over recent N days, except retries (attempts > 0)
            if normalize_text(t.content) in recent_norms and t.attempts == 0:
                continue

            if t.level == Level.L0:
                if self.cfg.l0_max_age_min > 0 and now_ms - t.created_at > self.cfg.l0_max_age_min * 60_000:
                    continue
                if dispatch_state.last_l0_at > 0 and now_ms - dispatch_state.last_l0_at < l0_gap_ms:
                    blocked_reasons.add("l0_gap")
                    continue
                if activity_recent:
                    blocked_reasons.add("l0_activity")
                    continue
            else:
                if t.level == Level.L1:
                    hold = self.funnel.hold_reason(t, now_ms)
                    if hold:
                        blocked_reasons.add(hold)
                        continue
                    if self.cfg.max_l1_per_day and dispatch_state.l1_count >= self.cfg.max_l1_per_day:
                        blocked_reasons.add("l1_budget")
                        continue
                if dispatch_state.last_task_at > 0 and now_ms - dispatch_state.last_task_at < task_gap_ms:
                    blocked_reasons.add("min_gap")
                    continue

            candidates.append(t)

        if not candidates:
            for reason in (
                "l0_activity", "l0_gap", "min_gap", "l1_budget",
                "l1_negative_feedback", "l1_low_value", "l1_stale",
            ):
                if reason in blocked_reasons:
                    return DispatchDecision(fire=False, reason=reason)
            return DispatchDecision(fire=False, reason="no_eligible")

        lane = {Level.L0: 0, Level.L2: 1, Level.L1: 2}
        pick = min(candidates, key=lambda t: (
            lane[t.level],
            -self.funnel.value(t, now_ms) if t.level == Level.L1 else 0,
            -self.scoring.score(t, now_ms), t.created_at, t.id,
        ))
        return DispatchDecision(fire=True, reason="ok", thought=pick)
