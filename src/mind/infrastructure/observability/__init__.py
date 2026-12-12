"""Structured JSONL audit logger subscribed to DomainEvent bus."""
from __future__ import annotations

import json
from pathlib import Path

from mind.domain.events import DomainEvent
from mind.domain.policies.time_window import day_key


class JsonlAuditLogger:
    def __init__(self, logs_dir: Path, tz_offset: int = 8) -> None:
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.tz_offset = tz_offset

    def handle(self, event: DomainEvent) -> None:
        day = day_key(event.ts, self.tz_offset)
        path = self.logs_dir / f"{day}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
