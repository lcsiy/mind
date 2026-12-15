"""Application service for L2 approval requests and owner controls."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from mind.domain.events import ApprovalRequested, EventBus, ThoughtControlled
from mind.domain.models import Level, PromptIdentity, ThoughtStatus
from mind.domain.policies.filters import ttl_ms
from mind.domain.policies.time_window import TimeWindow
from mind.domain.ports import AgentRuntime, BankViewProjector, Clock, StateRepository, ThoughtRepository
from mind.domain.state_machine import RESOLVED_STATUSES, transition
from mind.shared.templates import render_template


class ApprovalService:
    def __init__(
        self,
        *,
        clock: Clock,
        thoughts: ThoughtRepository,
        states: StateRepository,
        runtime: AgentRuntime,
        projector: BankViewProjector,
        events: EventBus,
        prompt_path: Path,
        mind_bin: Path,
        ttl_hours: dict[Level, int],
        exec_window: TimeWindow,
        identity: PromptIdentity = PromptIdentity(),
        bank_path: Path | None = None,
        batch_size: int = 3,
        min_interval_min: int = 10,
    ) -> None:
        self.clock = clock
        self.thoughts = thoughts
        self.states = states
        self.runtime = runtime
        self.projector = projector
        self.events = events
        self.prompt_path = Path(prompt_path)
        self.mind_bin = Path(mind_bin)
        self.identity = identity
        self.bank_path = Path(bank_path) if bank_path is not None else Path("thought-bank.md")
        self.ttl_hours = ttl_hours
        self.exec_window = exec_window
        self.batch_size = batch_size
        self.min_interval_ms = min_interval_min * 60_000

    def maybe_ask(
        self,
        *,
        now_ms: int | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        control = self.states.load_control()
        if control.paused:
            return {"fire": False, "reason": "paused"}
        if not self.exec_window.contains(now):
            return {"fire": False, "reason": "outside_exec_window"}

        awaiting = [
            t
            for t in self.thoughts.list_by_status([ThoughtStatus.AWAITING])
            if t.level == Level.L2 and not t.notified and not t.approved
        ]
        if not awaiting:
            return {"fire": False, "reason": "no_asks"}

        ask_state = self.states.get_json("ask_state", {})
        last_ask = int(ask_state.get("last_ask_at") or 0)
        if last_ask > 0 and now - last_ask < self.min_interval_ms:
            return {"fire": False, "reason": "min_interval"}

        if not self.prompt_path.is_file():
            return {"fire": False, "reason": "prompt_missing"}
        template = self.prompt_path.read_text(encoding="utf-8").strip()
        if not template:
            return {"fire": False, "reason": "prompt_empty"}

        batch = awaiting[: self.batch_size]
        lines = [
            f"- `{t.id}` [{t.level.value}] {t.content}（{t.date}"
            + (f"，{t.status_reason}" if t.status_reason else "")
            + "）"
            for t in batch
        ]
        prompt = render_template(
            template,
            {
                "ITEMS": "\n".join(lines),
                "OWNER_ID": self.identity.owner_id,
                "OWNER_NAME": self.identity.owner_name,
                "AGENT_NAME": self.identity.agent_name,
                "CHANNEL": self.identity.channel,
                "BANK_PATH": str(self.bank_path),
                "MIND_BIN": str(self.mind_bin),
            },
        )
        ids = tuple(t.id for t in batch)
        model = self.runtime.preferred_model()

        if dry_run:
            return {"fire": True, "dry_run": True, "ids": list(ids), "model": model}

        run_id = str(now)
        if not self.runtime.dispatch_ask(run_id, prompt, model):
            return {"fire": False, "reason": "dispatch_failed"}

        for t in batch:
            t.notified = True
            t.notified_at = now
        self.thoughts.save_many(batch)
        self.states.set_json(
            "ask_state",
            {"last_ask_at": now, "last_ids": list(ids)},
        )
        self.events.publish(ApprovalRequested(ts=now, run_id=run_id, thought_ids=ids))
        return {"fire": True, "run_id": run_id, "ids": list(ids), "total": len(awaiting)}

    def approve(self, thought_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        t = self.thoughts.find_by_prefix(thought_id)
        if t.is_observation or t.status == ThoughtStatus.DORMANT or t.status in RESOLVED_STATUSES:
            return {"ok": False, "error": f"cannot approve status={t.status.value}"}
        t.approved = True
        transition(t, ThoughtStatus.PENDING, now, "")
        self.thoughts.upsert(t)
        self.projector.render_active(self.thoughts.list_active())
        self.events.publish(ThoughtControlled(ts=now, thought_id=t.id, action="approve"))
        return {"ok": True, "id": t.id, "status": t.status.value}

    def drop(
        self,
        thought_id: str,
        reason: str = "用户丢弃",
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        t = self.thoughts.find_by_prefix(thought_id)
        transition(t, ThoughtStatus.DROPPED, now, reason)
        self.thoughts.upsert(t)
        self.projector.render_active(self.thoughts.list_active())
        self.events.publish(
            ThoughtControlled(ts=now, thought_id=t.id, action="drop", detail=reason)
        )
        return {"ok": True, "id": t.id, "status": t.status.value, "reason": reason}

    def feedback(
        self,
        thought_id: str,
        vote: str,
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        if vote not in ("up", "down"):
            return {"ok": False, "error": "vote must be up|down"}
        now = now_ms if now_ms is not None else self.clock.now_ms()
        t = self.thoughts.find_by_prefix(thought_id)
        t.feedback.append({"ts": now, "vote": vote})
        t.updated_at = now
        self.thoughts.upsert(t)
        self.events.publish(
            ThoughtControlled(ts=now, thought_id=t.id, action="feedback", detail=vote)
        )
        return {"ok": True, "id": t.id, "vote": vote}

    def set_level(
        self,
        thought_id: str,
        level_str: str,
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        lvl_key = level_str.strip().upper()
        if lvl_key not in ("L0", "L1", "L2", "L3"):
            return {"ok": False, "error": "level must be L0/L1/L2/L3"}
        level = Level(lvl_key)
        now = now_ms if now_ms is not None else self.clock.now_ms()
        t = self.thoughts.find_by_prefix(thought_id)
        if t.is_observation or t.status in (ThoughtStatus.DONE, ThoughtStatus.DORMANT):
            return {"ok": False, "error": f"cannot change level of {t.status.value} thought"}
        t.level = level
        t.expires_at = t.created_at + ttl_ms(level, self.ttl_hours)

        if level == Level.L3:
            transition(t, ThoughtStatus.DROPPED, now, "L3 永不自主执行")
        elif level == Level.L2:
            t.approved = False
            t.notified = False
            transition(t, ThoughtStatus.AWAITING, now, "L2 待批准")
        elif t.status in (
            ThoughtStatus.AWAITING,
            ThoughtStatus.DROPPED,
            ThoughtStatus.EXPIRED,
            ThoughtStatus.DUPLICATE,
        ):
            transition(t, ThoughtStatus.PENDING, now, "")
        else:
            t.status_reason = ""
            t.updated_at = now

        self.thoughts.upsert(t)
        self.projector.render_active(self.thoughts.list_active())
        self.events.publish(
            ThoughtControlled(ts=now, thought_id=t.id, action="set_level", detail=level.value)
        )
        return {"ok": True, "id": t.id, "level": level.value, "status": t.status.value}
