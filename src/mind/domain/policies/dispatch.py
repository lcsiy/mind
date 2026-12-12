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


@dataclass(frozen=True)
class DispatchDecision:
    fire: bool
    reason: str
    thought: Thought | None = None


class DispatchPolicy:
    def __init__(self, cfg: DispatchConfig, scoring: ScoringStrategy) -> None:
        self.cfg = cfg
        self.scoring = scoring
        self.window = TimeWindow(cfg.window_start, cfg.window_end, cfg.tz_offset_hours)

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
            if t.archived or t.status != ThoughtStatus.PENDING:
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
                if dispatch_state.last_l0_at > 0 and now_ms - dispatch_state.last_l0_at < l0_gap_ms:
                    blocked_reasons.add("l0_gap")
                    continue
                if activity_recent:
                    blocked_reasons.add("l0_activity")
                    continue
            else:
                if dispatch_state.last_task_at > 0 and now_ms - dispatch_state.last_task_at < task_gap_ms:
                    blocked_reasons.add("min_gap")
                    continue

            candidates.append(t)

        if not candidates:
            for reason in ("l0_activity", "l0_gap", "min_gap"):
                if reason in blocked_reasons:
                    return DispatchDecision(fire=False, reason=reason)
            return DispatchDecision(fire=False, reason="no_eligible")

        candidates.sort(key=lambda t: (-self.scoring.score(t, now_ms), t.created_at, t.id))
        return DispatchDecision(fire=True, reason="ok", thought=candidates[0])
