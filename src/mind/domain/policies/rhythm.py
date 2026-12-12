"""Rhythm policy deciding whether a thinking pulse should fire."""
from __future__ import annotations

import random
from dataclasses import dataclass

from mind.domain.models import ControlState, RhythmState
from mind.domain.policies.time_window import TimeWindow


@dataclass(frozen=True)
class RhythmConfig:
    window_start: str = "09:00"
    window_end: str = "23:00"
    gap_min: int = 30
    gap_jitter_min: int = 10
    trigger_prob: float = 0.70
    owner_cooldown_min: int = 10
    retry_min: int = 5
    max_pulses_per_day: int = 0
    tz_offset_hours: int = 8


@dataclass(frozen=True)
class RhythmDecision:
    fire: bool
    reason: str
    next_pulse_at: int | None = None


class RhythmPolicy:
    def __init__(self, cfg: RhythmConfig, rng: random.Random | None = None) -> None:
        self.cfg = cfg
        self.rng = rng or random.Random()
        self.window = TimeWindow(cfg.window_start, cfg.window_end, cfg.tz_offset_hours)

    def random_gap_min(self) -> int:
        return self.cfg.gap_min + self.rng.randint(0, max(0, self.cfg.gap_jitter_min))

    def next_pulse_after(self, now_ms: int) -> int:
        return self.window.advance_or_roll(
            now_ms,
            gap_min=self.random_gap_min(),
            jitter_min=self.cfg.gap_jitter_min,
            rng=self.rng,
        )

    def evaluate(
        self,
        now_ms: int,
        control: ControlState,
        rhythm: RhythmState,
        last_owner_active_ms: int,
        force: bool = False,
    ) -> RhythmDecision:
        if control.paused and not force:
            return RhythmDecision(fire=False, reason="paused")

        if not self.window.contains(now_ms) and not force:
            return RhythmDecision(fire=False, reason="outside_window")

        if not force and rhythm.next_pulse_at > now_ms:
            return RhythmDecision(fire=False, reason="not_due")

        if (
            self.cfg.max_pulses_per_day > 0
            and rhythm.fire_count >= self.cfg.max_pulses_per_day
            and not force
        ):
            nxt = self.window.next_start_ms(
                now_ms, jitter_min=self.cfg.gap_jitter_min, rng=self.rng
            )
            return RhythmDecision(fire=False, reason="daily_cap", next_pulse_at=nxt)

        if not force and self.rng.random() >= self.cfg.trigger_prob:
            return RhythmDecision(
                fire=False,
                reason="probability",
                next_pulse_at=self.next_pulse_after(now_ms),
            )

        cooldown_ms = self.cfg.owner_cooldown_min * 60_000
        if not force and cooldown_ms > 0 and last_owner_active_ms > 0:
            if now_ms - last_owner_active_ms < cooldown_ms:
                return RhythmDecision(
                    fire=False,
                    reason="cooldown",
                    next_pulse_at=self.next_pulse_after(now_ms),
                )

        return RhythmDecision(
            fire=True,
            reason="ok",
            next_pulse_at=self.next_pulse_after(now_ms),
        )
