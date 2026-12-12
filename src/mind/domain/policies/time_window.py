"""Pure timezone and time-window utilities (no system clock calls)."""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone


def make_tz(offset_hours: int = 8) -> timezone:
    return timezone(timedelta(hours=offset_hours))


def parse_hhmm(hhmm: str) -> time:
    hour, minute = hhmm.split(":", 1)
    return time(int(hour), int(minute))


def day_key(now_ms: int, offset_hours: int = 8) -> str:
    return datetime.fromtimestamp(now_ms / 1000, make_tz(offset_hours)).strftime("%Y-%m-%d")


def hhmm_now(now_ms: int, offset_hours: int = 8) -> str:
    return datetime.fromtimestamp(now_ms / 1000, make_tz(offset_hours)).strftime("%H:%M")


def time_reached(now_ms: int, target_hhmm: str, offset_hours: int = 8) -> bool:
    dt = datetime.fromtimestamp(now_ms / 1000, make_tz(offset_hours))
    cur = dt.time().replace(second=0, microsecond=0)
    return cur >= parse_hhmm(target_hhmm)


@dataclass(frozen=True)
class TimeWindow:
    start: str
    end: str
    offset_hours: int = 8

    def contains(self, now_ms: int) -> bool:
        dt = datetime.fromtimestamp(now_ms / 1000, make_tz(self.offset_hours))
        cur = dt.time().replace(second=0, microsecond=0)
        a, b = parse_hhmm(self.start), parse_hhmm(self.end)
        if a <= b:
            return a <= cur < b
        return cur >= a or cur < b

    def next_start_ms(
        self,
        now_ms: int,
        jitter_min: int = 0,
        rng: random.Random | None = None,
    ) -> int:
        tz = make_tz(self.offset_hours)
        dt = datetime.fromtimestamp(now_ms / 1000, tz)
        a = parse_hhmm(self.start)
        base = datetime(dt.year, dt.month, dt.day, a.hour, a.minute, tzinfo=tz)
        if base.timestamp() * 1000 <= now_ms:
            base += timedelta(days=1)
        extra = (rng or random.Random()).randint(0, max(0, jitter_min))
        return int((base + timedelta(minutes=extra)).timestamp() * 1000)

    def advance_or_roll(
        self,
        now_ms: int,
        gap_min: int,
        jitter_min: int = 0,
        rng: random.Random | None = None,
    ) -> int:
        nxt = now_ms + gap_min * 60_000
        if self.contains(nxt):
            return nxt
        return self.next_start_ms(nxt, jitter_min=jitter_min, rng=rng)
