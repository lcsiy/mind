"""Notifier adapter sending messages via OpenClaw CLI."""
from __future__ import annotations

from mind.domain.models import DeliveryResult
from mind.infrastructure.adapters.openclaw.cli_client import OpenClawCliClient


class OpenClawNotifier:
    """Delivers messages to a configured OpenClaw channel and target recipient."""

    def __init__(self, cli: OpenClawCliClient, *, channel: str, target: str) -> None:
        self.cli = cli
        self.channel = channel.strip()
        self.target = target.strip()

    def send(self, message: str, *, dry_run: bool = False) -> DeliveryResult:
        if not self.channel or not self.target:
            return DeliveryResult(
                ok=False,
                channel=self.channel,
                error="openclaw notifier requires non-empty channel and target",
                dry_run=dry_run,
            )
        res = self.cli.send_message(
            channel=self.channel,
            target=self.target,
            message=message,
            dry_run=dry_run,
        )
        data = res.data or {}
        raw_id = data.get("messageId") or data.get("message_id")
        if not raw_id and isinstance(data.get("payload"), dict):
            raw_id = data["payload"].get("messageId") or data["payload"].get("message_id")
        return DeliveryResult(
            ok=res.ok,
            channel=self.channel,
            message_id=str(raw_id) if raw_id else None,
            detail=data,
            error=res.stderr.strip() if not res.ok else "",
            dry_run=dry_run,
        )
