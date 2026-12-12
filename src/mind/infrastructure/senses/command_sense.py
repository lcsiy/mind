"""Declarative external command sense configured via [[senses.commands]]."""
from __future__ import annotations

import json
import subprocess

from mind.domain.models import Percept, SenseContext, SenseKind, make_percept_id


class CommandSense:
    """Allows registering any lightweight external CLI/MCP probe in mind.toml."""

    def __init__(
        self,
        *,
        name: str,
        command: list[str],
        enabled: bool = True,
        weight: float = 1.0,
        cooldown_min: int = 120,
        timeout_sec: int = 15,
        max_items: int = 3,
        fmt: str = "lines",
        ttl_hours: int = 12,
    ) -> None:
        self._name = name
        self.command = list(command)
        self._enabled = enabled
        self._weight = weight
        self._cooldown_ms = max(0, cooldown_min) * 60_000
        self.timeout_sec = max(3, timeout_sec)
        self.max_items = max(1, max_items)
        self.fmt = fmt
        self.ttl_ms = ttl_hours * 3600 * 1000

    @property
    def name(self) -> str:
        return self._name

    @property
    def kind(self) -> SenseKind:
        return SenseKind.EXTERNAL

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def weight(self) -> float:
        return self._weight

    @property
    def cooldown_ms(self) -> int:
        return self._cooldown_ms

    def perceive(self, ctx: SenseContext) -> list[Percept]:
        if not self.command:
            return []
        proc = subprocess.run(
            self.command,
            capture_output=True,
            text=True,
            timeout=self.timeout_sec,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "command sense failed").strip()[:300])
        raw = (proc.stdout or "").strip()
        if not raw:
            return []

        items: list[str] = []
        if self.fmt == "json":
            data = json.loads(raw)
            if isinstance(data, list):
                items = [str(x).strip() for x in data if str(x).strip()]
            elif isinstance(data, dict) and isinstance(data.get("items"), list):
                items = [str(x).strip() for x in data["items"] if str(x).strip()]
            else:
                items = [json.dumps(data, ensure_ascii=False)]
        else:
            items = [ln.strip() for ln in raw.splitlines() if ln.strip()]

        percepts: list[Percept] = []
        for summary in items[: self.max_items]:
            percepts.append(
                Percept(
                    id=make_percept_id(self._name, summary, ctx.now_ms),
                    sense=self._name,
                    kind=self.kind,
                    summary=summary[:300],
                    observed_at=ctx.now_ms,
                    expires_at=ctx.now_ms + self.ttl_ms,
                    tags=(self._name,),
                )
            )
        return percepts
