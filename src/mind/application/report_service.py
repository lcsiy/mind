"""Application service for daily ledger generation and report dispatch."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4
from typing import Any

from mind.application.turn_monitor import turn_summary
from mind.application.written_result import read_result
from mind.application.ideation_service import daily_intake
from mind.domain.events import EventBus, LedgerGenerated, ReportDispatched
from mind.domain.models import Level, PromptIdentity, ThoughtStatus
from mind.domain.policies.dispatch import DispatchPolicy
from mind.domain.policies.time_window import day_key
from mind.domain.ports import (
    AgentRuntime,
    Clock,
    Notifier,
    PerceptRepository,
    StateRepository,
    ThoughtRepository,
)
from mind.shared.fs import atomic_write
from mind.shared.templates import render_template


class ReportService:
    def __init__(
        self,
        *,
        clock: Clock,
        thoughts: ThoughtRepository,
        percepts: PerceptRepository,
        states: StateRepository,
        runtime: AgentRuntime,
        events: EventBus,
        prompt_path: Path,
        reports_dir: Path,
        bank_path: Path,
        mind_bin: Path,
        dispatch_policy: DispatchPolicy,
        draft_notifier: Notifier | None = None,
        identity: PromptIdentity = PromptIdentity(),
        max_pulses_per_day: int = 0,
        recent_dedupe_days: int = 3,
        tz_offset_hours: int = 8,
    ) -> None:
        self.clock = clock
        self.thoughts = thoughts
        self.percepts = percepts
        self.states = states
        self.runtime = runtime
        self.events = events
        self.prompt_path = Path(prompt_path)
        self.reports_dir = Path(reports_dir)
        self.bank_path = Path(bank_path)
        self.mind_bin = Path(mind_bin)
        self.dispatch_policy = dispatch_policy
        self.identity = identity
        self.draft_notifier = draft_notifier
        self.max_pulses_per_day = max_pulses_per_day
        self.recent_dedupe_days = recent_dedupe_days
        self.tz_offset_hours = tz_offset_hours

    def generate_ledger(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        today = day_key(now, self.tz_offset_hours)
        rhythm = self.states.load_rhythm(today)
        dispatch_state = self.states.load_dispatch(
            today, self.recent_dedupe_days * 86_400_000, now
        )
        active = self.thoughts.list_active()
        intake = daily_intake(self.states.get_json("processed_inbox"), today)
        funnel = self.dispatch_policy.snapshot(active, dispatch_state, now)
        pending = [t for t in active if t.status == ThoughtStatus.PENDING]
        awaiting = [t for t in active if t.status == ThoughtStatus.AWAITING]
        oldest = min(pending, key=lambda t: t.created_at) if pending else None

        new_today = self.thoughts.list_created_on_day(today)
        done_today = self.thoughts.list_done_on_day(today, self.tz_offset_hours)
        recent_percepts = [
            p for p in self.percepts.list_recent(now, limit=6) if p.kind.value == "external"
        ]

        turns = turn_summary(self.states, today)["today"].get("think", {})
        pulse_cap = "∞" if self.max_pulses_per_day <= 0 else str(self.max_pulses_per_day)
        level_summary = " / ".join(
            f"{lvl.value} {sum(1 for t in new_today if t.level == lvl and not t.is_observation)}"
            for lvl in (Level.L0, Level.L1, Level.L2, Level.L3)
        )

        lines = [
            f"# 账本 {today}",
            "",
            f"- 思考已提交 {rhythm.fire_count} 次（上限 {pulse_cap}）",
            (f"- 今日回合终态：成功 {turns.get('succeeded', 0)}，失败 {turns.get('failed', 0)}，"
             f"超时 {turns.get('timeout', 0)}") if turns else "- 今日暂无思考回执统计",
            f"- 入库原始念头 {intake['total']} 条，合并 {intake['duplicate']} 条，过滤丢弃 {intake['dropped']} 条",
            f"- L1 随机遗忘 {intake['forgotten']} 条，独立复现唤起 {intake['awakened']} 条，当前休眠 {funnel['dormant']} 条",
            f"- 新增记录 {len(new_today)} 条（观察 {sum(t.is_observation for t in new_today)} / {level_summary}）",
            f"- 当前观察 {funnel['observing']} 条，L1 暂存 {funnel['held']} 条，通过价值筛选（含重试）{funnel['qualified']} 条",
            f"- 今日自主预算 {funnel['l1_used']}/{funnel['l1_limit'] or '不限'}（含重试）",
            f"- 派发 {dispatch_state.exec_count} 次（L0 消息 {dispatch_state.l0_count}，任务 {dispatch_state.task_count}）",
            f"- 完成：{len(done_today)} 条",
            f"- 活跃 pending：{len(pending)} 条；awaiting：{len(awaiting)} 条",
        ]
        if oldest:
            age_days = max(0.0, (now - oldest.created_at) / 86_400_000)
            lines.append(
                f"- 最老 pending：{oldest.date}（{age_days:.1f} 天） `{oldest.id}` {oldest.content[:40]}"
            )
        else:
            lines.append("- 最老 pending：无")

        if awaiting:
            lines.extend(["", "## 等你点头（L2 / blocked）"])
            for t in sorted(awaiting, key=lambda x: x.created_at):
                lines.append(f"- `{t.id}` [{t.level.value}] {t.content}（{t.date}）")

        executed_today = [
            x
            for x in dispatch_state.recent_executed
            if isinstance(x, dict)
            and day_key(int(x.get("ts") or 0), self.tz_offset_hours) == today
        ]
        if executed_today:
            lines.extend(["", "## 今日执行"])
            for item in executed_today:
                tid = str(item.get("id") or "")
                rec = self.thoughts.get(tid)
                if rec:
                    lines.append(
                        f"- `{tid}` [{rec.level.value}] {rec.status.value} — {rec.content[:60]}"
                    )

        if recent_percepts:
            lines.extend(["", "## 今日外部世界感知"])
            for p in recent_percepts:
                lines.append(f"- `{p.id}` ({p.sense}) {p.summary[:80]}")

        self.reports_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.reports_dir / f"ledger-{today}.md"
        atomic_write(out_path, "\n".join(lines).rstrip() + "\n")
        self.events.publish(LedgerGenerated(ts=now, day=today, path=str(out_path)))
        return {
            "ok": True,
            "day": today,
            "path": str(out_path),
            "pending": len(pending),
            "awaiting": len(awaiting),
            "intake": intake,
            "funnel": funnel,
        }

    def _snapshot(self, today: str, now: int) -> str:
        intake = daily_intake(self.states.get_json("processed_inbox"), today)
        lines = [
            (f"{today} 截至本轮，念头 {intake['total']}，观察 {intake['observing']}，"
            f"唤起 {intake['awakened']}，合并 {intake['duplicate']}。")
        ]
        current = self.thoughts.list_created_on_day(today)
        completed = self.thoughts.list_done_on_day(today, self.tz_offset_hours)
        waiting = self.thoughts.list_by_status([ThoughtStatus.AWAITING])
        notes = [
            x for x in current
            if x.is_observation and not x.percept_ids
            and x.status in (ThoughtStatus.OBSERVING, ThoughtStatus.EXPIRED)
        ]
        for label, rows in (("完成", completed), ("观察", notes), ("待确认", waiting)):
            lines.append(f"{label}共 {len(rows)} 条，摘录：")
            for item in sorted(rows, key=lambda x: x.updated_at)[-4:]:
                title = " ".join(item.content.split())[:85]
                lines.append(f"{item.level.value if not item.is_observation else '观察'} {item.id} {title}")
        return "\n".join(lines)[:1600]

    def collect_draft(self, now: int) -> str | None:
        if self.draft_notifier is None:
            return None
        job = self.states.get_json("report_draft", {})
        if job.get("status") != "waiting":
            return None

        def record(status: str) -> str:
            job["status"] = status
            self.states.set_json("report_draft", job, now)
            return status

        if job["day"] != day_key(now, self.tz_offset_hours) or now >= job["deadline"]:
            return record("expired")
        if self.states.load_control().paused:
            return record("cancelled")
        result = read_result(self.reports_dir / f"draft-{job['id']}.json")
        if result is None:
            return None
        text = result.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 800 or text.strip() == "NO_REPLY":
            return record("invalid")
        record("attempted")
        try:
            receipt = self.draft_notifier.send(text.strip())
        except Exception:
            return record("unconfirmed")
        return record("sent" if receipt.ok and receipt.message_id else "unconfirmed")

    def dispatch_report(
        self,
        *,
        now_ms: int | None = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        control = self.states.load_control()
        if control.paused and not force:
            return {"fire": False, "reason": "paused"}
        if not self.prompt_path.is_file():
            return {"fire": False, "reason": "prompt_missing"}
        template = self.prompt_path.read_text(encoding="utf-8").strip()
        if not template:
            return {"fire": False, "reason": "prompt_empty"}

        today = day_key(now, self.tz_offset_hours)
        ledger_path = self.reports_dir / f"ledger-{today}.md"
        drafting = self.draft_notifier is not None
        if drafting and self.states.get_json("report_draft", {}).get("day") == today:
            return {"fire": False, "reason": "already_dispatched"}
        if drafting and ("{{RESULT_PATH}}" not in template or "{{SNAPSHOT}}" not in template):
            return {"fire": False, "reason": "missing_draft_placeholders"}
        draft_id = uuid4().hex
        if not dry_run and not ledger_path.is_file():
            self.generate_ledger(now_ms=now)

        prompt = render_template(
            template,
            {
                "LEDGER_PATH": str(ledger_path),
                "RESULT_PATH": str(self.reports_dir / f"draft-{draft_id}.json"),
                "SNAPSHOT": self._snapshot(today, now) if drafting else "",
                "BANK_PATH": str(self.bank_path),
                "OWNER_ID": self.identity.owner_id,
                "OWNER_NAME": self.identity.owner_name,
                "AGENT_NAME": self.identity.agent_name,
                "CHANNEL": self.identity.channel,
                "MIND_BIN": str(self.mind_bin),
            },
        )
        model = self.runtime.preferred_model()
        if dry_run:
            return {"fire": True, "dry_run": True, "day": today, "model": model}

        if not self.runtime.dispatch_report(today, prompt, model):
            return {"fire": False, "reason": "dispatch_failed"}

        if drafting:
            self.states.set_json("report_draft", {
                "day": today, "id": draft_id, "status": "waiting", "deadline": now + 20 * 60_000,
            }, now)
        self.events.publish(ReportDispatched(ts=now, day=today, run_id=today))
        return {"fire": True, "day": today, "model": model}
