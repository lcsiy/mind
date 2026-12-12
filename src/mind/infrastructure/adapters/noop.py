"""Built-in no-op / standalone adapters requiring no external agent host."""
from __future__ import annotations

from typing import Any

from mind.domain.models import DeliveryResult


class NoopAgentRuntime:
    """Standalone AgentRuntime that records/accepts dispatches without external execution."""

    def __init__(self, model: str | None = None) -> None:
        self._model = model

    def preferred_model(self) -> str | None:
        return self._model

    def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool:
        return True

    def dispatch_exec(self, thought_id: str, prompt: str, model: str | None) -> bool:
        return True

    def dispatch_ask(self, run_id: str, prompt: str, model: str | None) -> bool:
        return True

    def dispatch_report(self, day: str, prompt: str, model: str | None) -> bool:
        return True

    def maintenance_cleanup(self, stale_age_ms: int, now_ms: int) -> dict[str, Any]:
        return {"removed": [], "reset_sessions": []}


class StdoutNotifier:
    """Standalone Notifier returning the planned payload in DeliveryResult without external I/O."""

    def __init__(self, channel: str = "stdout") -> None:
        self.channel = channel

    def send(self, message: str, *, dry_run: bool = False) -> DeliveryResult:
        return DeliveryResult(
            ok=True,
            channel=self.channel,
            message_id=None,
            detail={"message": message},
            dry_run=dry_run,
        )


class NullConversationSource:
    """Empty ConversationSource used when no host conversation history is connected."""

    def get_last_owner_active_ms(self) -> int:
        return 0

    def format_recent_chat(
        self,
        now_ms: int,
        max_interactive: int = 16,
        max_proactive: int = 5,
        max_total_chars: int = 5000,
    ) -> str:
        return "（暂无近期对话记录）"
