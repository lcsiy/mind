"""Conservative scope checks for autonomous L1 actions, independent of similarity."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from mind.domain.models import Thought, normalize_text

# Prefer the first explicit work date over later comparisons or a dated output path.
_DATE = re.compile(
    r"今日|今天|今早|今午|今晚|昨日|昨天|昨晚|明日|明天|"
    r"(?<![\d:])(?:(\d{4})[-/年])?(\d{1,2})[-/月](\d{1,2})(?![\d:])"
)
_OFFSETS = {"昨日": -1, "昨天": -1, "昨晚": -1, "明日": 1, "明天": 1}
_PERIODS = {
    "凌晨": "凌晨",
    "上午": "上午",
    "早上": "上午",
    "今早": "上午",
    "早盘": "上午",
    "午后": "下午",
    "下午": "下午",
    "中午": "中午",
    "午间": "中午",
    "晚上": "晚上",
    "今晚": "晚上",
    "昨晚": "晚上",
    "全天": "全天",
}
_PERIOD = re.compile("|".join(_PERIODS))
_PHASE = re.compile("开盘|收盘|盘前|盘后|盘中")
_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
_RANGE = re.compile(r"\s*(?:[-–—~至到])\s*")
_PATH = re.compile(
    r"(?<![\w./-])[\w./-]+\."
    r"(?:md|txt|log|csv|tsv|jsonl?|ya?ml|toml|py|js|ts|db|sqlite|xlsx|pdf|html)(?![A-Za-z0-9_])"
)
_OUTPUT_VERBS = "写入|保存到|导出到|输出到|追加到|记录到|记入|记到|生成"
_OUTPUT = re.compile(rf"(?:{_OUTPUT_VERBS})\s*[`\x22']?$")
_EDIT = re.compile(r"(?<!不)(?:修改|修正|更正|改写|修订|更新文件)")
_CHECK = re.compile("检查|查看|核查|核对|复核|抽查|对比|排查")
_FILE_BOUNDARY = re.compile(
    rf"(?:{_CHECK.pattern}|{_EDIT.pattern}|{_OUTPUT_VERBS}|读取|整理|对照|分析)(?=[\w./-]+\.)"
)
_OPTIONAL_OUTPUT = re.compile(
    rf"[,;。]\s*(?:并)?(?:必要时|如有需要|酌情|可选|视[^,;。]{{0,12}}是否)"
    rf"\s*(?:同步)?(?:{_OUTPUT_VERBS})[^,;。]*"
)


def _work_date(text: str, day: str) -> str:
    match = _DATE.search(text)
    if not match:
        return ""
    year, month, number = match.groups()
    try:
        if month:
            return date(int(year or day[:4]), int(month), int(number)).isoformat()
        return (date.fromisoformat(day) + timedelta(days=_OFFSETS.get(match[0], 0))).isoformat()
    except ValueError:
        return match[0]


def _time_window(text: str) -> str:
    start = _CLOCK.search(text)
    if not start:
        return ""
    window = start[0].zfill(5)
    separator = _RANGE.match(text, start.end())
    if separator and (end := _CLOCK.match(text, separator.end())):
        window += "-" + end[0].zfill(5)
    return window


@dataclass(frozen=True)
class ActionScope:
    day: str
    period: str
    phase: str
    window: str
    files: frozenset[str]
    outputs: frozenset[str]
    operation: str

    @classmethod
    def extract(cls, thought: Thought) -> ActionScope:
        text = normalize_text(thought.content)
        # Only required artifacts define identity. A recurrence never adds options
        # from its own wording to the canonical task.
        text = _OPTIONAL_OUTPUT.sub(" ", text)
        text = _FILE_BOUNDARY.sub(r"\g<0> ", text)
        paths = list(_PATH.finditer(text))
        files = frozenset(m[0] for m in paths)
        outputs = frozenset(m[0] for m in paths if _OUTPUT.search(text, 0, m.start()))
        # A path like reports/2026-01-01.md must not supply the work date.
        plain = _PATH.sub(" ", text)
        period = _PERIOD.search(plain)
        phase = _PHASE.search(plain)
        operation = "edit" if _EDIT.search(plain) else "check" if _CHECK.search(plain) else ""
        window = _time_window(plain)
        work_date = _work_date(plain, thought.date)
        if not work_date and (period or phase or window):
            work_date = thought.date
        return cls(
            work_date,
            _PERIODS[period[0]] if period else "",
            phase[0] if phase else "",
            window,
            files,
            outputs,
            operation,
        )

    def conflicts(self, other: ActionScope) -> bool:
        return any(
            left and right and left != right
            for left, right in (
                (self.day, other.day),
                (self.period, other.period),
                (self.phase, other.phase),
                (self.window, other.window),
                (self.files, other.files),
                (self.outputs, other.outputs),
                (self.operation, other.operation),
            )
        )

    def anchored(self, other: ActionScope) -> bool:
        return bool(
            (self.files and self.files == other.files)
            or (self.window and self.window == other.window)
        )
