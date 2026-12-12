"""Internal sense: recent main DM conversation transcript."""
from __future__ import annotations

from mind.domain.models import Percept, SenseContext, SenseKind, make_percept_id
from mind.infrastructure.openclaw.session_reader import OpenClawSessionReader


class RecentChatSense:
    def __init__(
        self,
        reader: OpenClawSessionReader,
        *,
        enabled: bool = True,
        max_interactive: int = 16,
        max_proactive: int = 5,
        max_chars: int = 5000,
        ttl_hours: int = 12,
    ) -> None:
        self._reader = reader
        self._enabled = enabled
        self.max_interactive = max_interactive
        self.max_proactive = max_proactive
        self.max_chars = max_chars
        self.ttl_ms = ttl_hours * 3600 * 1000

    @property
    def name(self) -> str:
        return "recent_chat"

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
        formatted = self._reader.format_recent_chat(
            now_ms=ctx.now_ms,
            max_interactive=self.max_interactive,
            max_proactive=self.max_proactive,
            max_total_chars=self.max_chars,
        )
        return [
            Percept(
                id=make_percept_id(self.name, formatted[:120], ctx.now_ms),
                sense=self.name,
                kind=self.kind,
                summary=formatted,
                observed_at=ctx.now_ms,
                expires_at=ctx.now_ms + self.ttl_ms,
                tags=("chat",),
                metadata={"last_owner_active_ms": ctx.last_owner_active_ms},
            )
        ]
