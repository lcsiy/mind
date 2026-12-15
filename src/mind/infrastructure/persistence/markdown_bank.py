"""Read-only Markdown bank & monthly archive projector."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Sequence

from mind.domain.models import Thought, ThoughtStatus
from mind.domain.policies.time_window import day_key
from mind.shared.fs import atomic_write

STATUS_MARK: dict[ThoughtStatus, str] = {
    ThoughtStatus.DORMANT: "z",
    ThoughtStatus.OBSERVING: "?",
    ThoughtStatus.PENDING: " ",
    ThoughtStatus.EXECUTING: " ",
    ThoughtStatus.DONE: "x",
    ThoughtStatus.AWAITING: "~",
    ThoughtStatus.DROPPED: "-",
    ThoughtStatus.EXPIRED: "-",
    ThoughtStatus.DUPLICATE: "-",
}


# atomic_write is imported from mind.shared.fs


def _format_thought_line(t: Thought, include_outcome: bool = False, tz_offset: int = 8) -> str:
    mark = STATUS_MARK.get(t.status, " ")
    src = f"（来源：{t.source}）" if t.source else ""
    body = t.content.replace("\n", " ")
    label = "观察" if t.is_observation else t.level.value
    line = f"- [{mark}] [{label}] {body}{src}  `#{t.id}`"
    if include_outcome:
        day = day_key(t.updated_at or t.created_at, tz_offset)
        suffix = f" → {t.status.value} {day}"
        if t.status_reason and t.status != ThoughtStatus.DONE:
            suffix += f"（{t.status_reason}）"
        line += suffix
    elif t.status == ThoughtStatus.AWAITING and t.approved:
        line += "（已批准，排队中）"
    elif t.status == ThoughtStatus.EXECUTING:
        line += "（执行中）"
    elif t.seen_count > 1:
        line += f"（共振 ×{t.seen_count}）"
    return line


class MarkdownBankProjector:
    """Projects SQLite active/archived thoughts into human-readable Markdown files."""

    def __init__(
        self,
        bank_path: Path,
        archive_dir: Path,
        tz_offset: int = 8,
        *,
        bank_title: str = "Thought Bank",
        owner_name: str = "Owner",
        archive_prefix: str = "thought-bank-archive",
    ) -> None:
        self.bank_path = Path(bank_path)
        self.archive_dir = Path(archive_dir)
        self.tz_offset = tz_offset
        self.bank_title = bank_title or "Thought Bank"
        self.owner_name = owner_name or "Owner"
        self.archive_prefix = archive_prefix or "thought-bank-archive"

    def render_active(self, thoughts: Sequence[Thought]) -> None:
        lines = [
            f"# {self.bank_title}",
            "",
            "> 本文件由 Mind 根据本地 SQLite 账本自动同步渲染，仅供人眼查阅。",
            f"> 状态：`[?]` 仅观察 / `[z]` 休眠 / `[ ]` 候选或执行中 / `[x]` 已完成 / `[~]` 待 {self.owner_name} 决策 / `[-]` 丢弃或过期",
            "> 分级：`[L0]` 即时消息 / `[L1]` 自主候选 / `[L2]` 需授权决策 / `[L3]` 永不自主",
        ]
        by_date: dict[str, list[Thought]] = defaultdict(list)
        for t in thoughts:
            if not t.archived:
                by_date[t.date].append(t)

        if not by_date:
            lines.extend(["", "_当前暂无活跃想法。_"])
        else:
            for date in sorted(by_date):
                lines.extend(["", f"## {date}"])
                for t in sorted(by_date[date], key=lambda x: (x.created_at, x.id)):
                    lines.append(_format_thought_line(t, include_outcome=False, tz_offset=self.tz_offset))

        atomic_write(self.bank_path, "\n".join(lines).rstrip() + "\n")

    def append_archive(self, thoughts: Sequence[Thought], now_ms: int) -> str | None:
        if not thoughts:
            return None
        month = day_key(now_ms, self.tz_offset)[:7]
        archive_path = self.archive_dir / f"{self.archive_prefix}-{month}.md"
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not archive_path.exists()

        by_date: dict[str, list[str]] = defaultdict(list)
        for t in sorted(thoughts, key=lambda x: (x.date, x.created_at, x.id)):
            by_date[t.date].append(
                _format_thought_line(t, include_outcome=True, tz_offset=self.tz_offset)
            )
            if t.result_path:
                by_date[t.date].append(f"  - result: {t.result_path}")

        chunks: list[str] = []
        if is_new:
            chunks.append(f"# {self.bank_title}归档 · {month}\n")
        for date in sorted(by_date):
            chunks.append(f"\n## {date}\n")
            for ln in by_date[date]:
                chunks.append(ln + "\n")

        with open(archive_path, "a", encoding="utf-8") as f:
            f.write("".join(chunks))
        return str(archive_path)
