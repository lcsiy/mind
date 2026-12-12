"""Internal sense: lightweight glimpse into today's and yesterday's memory notes."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from mind.domain.models import Percept, SenseContext, SenseKind, make_percept_id
from mind.domain.policies.time_window import make_tz


class MemoryGlimpseSense:
    def __init__(
        self,
        workspace_dir: Path,
        *,
        enabled: bool = True,
        max_chars: int = 1500,
        ttl_hours: int = 12,
        tz_offset_hours: int = 8,
    ) -> None:
        self.memory_dir = Path(workspace_dir) / "memory"
        self._enabled = enabled
        self.max_chars = max_chars
        self.ttl_ms = ttl_hours * 3600 * 1000
        self.tz_offset_hours = tz_offset_hours

    @property
    def name(self) -> str:
        return "memory_glimpse"

    @property
    def kind(self) -> SenseKind:
        return SenseKind.INTERNAL

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def weight(self) -> float:
        return 1.0

    @property
    def cooldown_ms(self) -> int:
        return 0

    def perceive(self, ctx: SenseContext) -> list[Percept]:
        tz = make_tz(self.tz_offset_hours)
        dt = datetime.fromtimestamp(ctx.now_ms / 1000, tz)
        today_name = dt.strftime("%Y-%m-%d.md")
        yday_name = (dt - timedelta(days=1)).strftime("%Y-%m-%d.md")

        snippets: list[str] = []
        budget = self.max_chars
        for fname in (today_name, yday_name):
            path = self.memory_dir / fname
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
            if not text:
                continue
            tail = text[-min(len(text), max(300, budget // 2)):].strip()
            block = f"[{fname} 末尾]\n{tail}"
            snippets.append(block)
            budget -= len(block)
            if budget <= 0:
                break

        if not snippets:
            return []
        summary = "\n\n".join(snippets)
        if len(summary) > self.max_chars:
            summary = summary[-self.max_chars:]
        return [
            Percept(
                id=make_percept_id(self.name, summary[:120], ctx.now_ms),
                sense=self.name,
                kind=self.kind,
                summary=summary,
                observed_at=ctx.now_ms,
                expires_at=ctx.now_ms + self.ttl_ms,
                tags=("memory",),
            )
        ]
