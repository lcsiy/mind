"""Host-agnostic JSONL ConversationSource reading structured message logs."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from mind.domain.policies.time_window import make_tz


@dataclass(frozen=True)
class _JsonlMessage:
    ts: int
    role: str  # "user" | "assistant" | "proactive"
    content: str


def _normalize_line(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)] + "…"


def _format_age(now_ms: int, ts_ms: int) -> str:
    diff_min = max(0, (now_ms - ts_ms) // 60_000)
    if diff_min < 1:
        return "刚刚"
    if diff_min < 60:
        return f"{diff_min} 分钟前"
    hours, rem = divmod(diff_min, 60)
    if hours < 24:
        return f"{hours} 小时 {rem} 分钟前" if rem else f"{hours} 小时前"
    return f"{hours // 24} 天前"


class JsonlConversationSource:
    """Reads recent chat messages from a generic UTF-8 JSONL transcript file."""

    def __init__(
        self,
        path: Path | str,
        *,
        owner_name: str = "Owner",
        agent_name: str = "Assistant",
        tz_offset_hours: int = 8,
    ) -> None:
        self.path = Path(path)
        self.owner_name = owner_name or "Owner"
        self.agent_name = agent_name or "Assistant"
        self.tz_offset_hours = tz_offset_hours

    def _load_messages(self, max_scan_lines: int = 500) -> list[_JsonlMessage]:
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []

        msgs: list[_JsonlMessage] = []
        for raw in lines[-max_scan_lines:]:
            line = raw.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            role = str(row.get("role") or "").strip().lower()
            if role not in ("user", "assistant", "proactive"):
                continue
            content = str(row.get("content") or row.get("text") or "").strip()
            if not content:
                continue
            try:
                ts = int(row.get("ts") or row.get("created_at") or 0)
            except (TypeError, ValueError):
                ts = 0
            msgs.append(_JsonlMessage(ts=ts, role=role, content=content))
        msgs.sort(key=lambda m: m.ts)
        return msgs

    def get_last_owner_active_ms(self) -> int:
        user_ts = [m.ts for m in self._load_messages() if m.role == "user" and m.ts > 0]
        return max(user_ts, default=0)

    def format_recent_chat(
        self,
        now_ms: int,
        max_interactive: int = 16,
        max_proactive: int = 5,
        max_total_chars: int = 5000,
    ) -> str:
        msgs = self._load_messages()
        if not msgs:
            return "（暂无近期对话记录）"

        interactive = [m for m in msgs if m.role in ("user", "assistant")][-max_interactive:]
        proactive = [m for m in msgs if m.role == "proactive"][-max_proactive:]
        merged = sorted([*interactive, *proactive], key=lambda m: m.ts)

        tz = make_tz(self.tz_offset_hours)
        now_str = datetime.fromtimestamp(now_ms / 1000, tz).strftime("%Y-%m-%d %H:%M")
        last_user = max((m.ts for m in merged if m.role == "user" and m.ts > 0), default=0)
        if last_user:
            lu_str = datetime.fromtimestamp(last_user / 1000, tz).strftime("%m-%d %H:%M")
            header = (
                f"（近期对话记录，按时间正序；当前 {now_str}，"
                f"{self.owner_name} 最后发言于 {lu_str}，{_format_age(now_ms, last_user)}）"
            )
        else:
            header = (
                f"（近期对话记录，按时间正序；当前 {now_str}，"
                f"近期窗口内 {self.owner_name} 尚未发言）"
            )

        entries: list[str] = []
        for m in merged:
            ts_str = (
                datetime.fromtimestamp(m.ts / 1000, tz).strftime("%m-%d %H:%M")
                if m.ts > 0
                else "--:--"
            )
            if m.role == "user":
                speaker, body = self.owner_name, _normalize_line(m.content, 600)
            elif m.role == "assistant":
                speaker, body = self.agent_name, _normalize_line(m.content, 450)
            else:
                speaker, body = f"{self.agent_name}（主动消息）", _normalize_line(m.content, 240)
            entries.append(f"- [{ts_str}] {speaker}: {body}")

        selected: list[str] = []
        total = len(header) + 1
        for entry in reversed(entries):
            cost = len(entry) + 1
            if selected and total + cost > max_total_chars:
                break
            selected.append(entry)
            total += cost
        selected.reverse()
        return "\n".join([header, *selected])
