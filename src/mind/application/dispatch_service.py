"""Application service for result reaping, lease recovery, and execution dispatch."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from mind.domain.events import EventBus, LeaseExpired, ThoughtCompleted, ThoughtDispatched, ThoughtFiltered
from mind.domain.models import (
    ExecutionResult,
    Level,
    Outcome,
    PromptIdentity,
    ThoughtStatus,
    normalize_text,
)
from mind.domain.policies.dispatch import DispatchPolicy
from mind.domain.policies.filters import ExpiryConfig, evaluate_expiry
from mind.domain.policies.time_window import day_key
from mind.domain.ports import (
    AgentRuntime,
    BankViewProjector,
    Clock,
    Notifier,
    ConversationSource,
    StateRepository,
    ThoughtRepository,
)
from mind.domain.state_machine import RESOLVED_STATUSES, transition
from mind.shared.fs import atomic_write
from mind.shared.templates import render_template

_OUTCOME_RE = re.compile(r"^\s*(?:-\s*)?outcome:\s*(done|blocked|failed)\b", re.IGNORECASE)


def parse_result_file(thought_id: str, path: Path) -> ExecutionResult | None:
    try:
        raw = path.read_text(encoding="utf-8")
        mtime = int(path.stat().st_mtime * 1000)
    except (OSError, UnicodeDecodeError):
        return None
    sig = f"{mtime}:{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]}"

    if path.suffix == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        out_str = str(data.get("outcome") or "").strip().lower()
        if out_str not in ("done", "blocked", "failed"):
            return None
        raw_artifacts = data.get("artifacts")
        if raw_artifacts is None:
            raw_artifacts = []
        elif not isinstance(raw_artifacts, list):
            return None
        artifacts = tuple(str(a) for a in raw_artifacts if str(a).strip())
        msg_id = data.get("message_id")
        return ExecutionResult(
            thought_id=thought_id,
            outcome=Outcome(out_str),
            summary=str(data.get("summary") or ""),
            artifacts=artifacts,
            message_id=str(msg_id) if msg_id else None,
            raw_path=str(path),
            sig=sig,
        )

    # Markdown fallback
    outcome: Outcome | None = None
    for line in raw.splitlines():
        m = _OUTCOME_RE.match(line)
        if m:
            outcome = Outcome(m.group(1).lower())
            break
    if outcome is None:
        return None
    return ExecutionResult(
        thought_id=thought_id,
        outcome=outcome,
        summary="",
        raw_path=str(path),
        sig=sig,
    )


class DispatchService:
    def __init__(
        self,
        *,
        clock: Clock,
        thoughts: ThoughtRepository,
        states: StateRepository,
        runtime: AgentRuntime,
        projector: BankViewProjector,
        conversation: ConversationSource,
        dispatch_policy: DispatchPolicy,
        events: EventBus,
        prompt_path: Path,
        results_dir: Path,
        mind_bin: Path,
        identity: PromptIdentity = PromptIdentity(),
        bank_path: Path | None = None,
        tz_offset_hours: int = 8,
        record_execution_fn=None,
        direct_notifier: Notifier | None = None,
    ) -> None:
        self.clock = clock
        self.thoughts = thoughts
        self.states = states
        self.runtime = runtime
        self.projector = projector
        self.conversation = conversation
        self.dispatch_policy = dispatch_policy
        self.events = events
        self.prompt_path = Path(prompt_path)
        self.results_dir = Path(results_dir)
        self.mind_bin = Path(mind_bin)
        self.identity = identity
        self.bank_path = Path(bank_path) if bank_path is not None else Path("thought-bank.md")
        self.expiry_cfg = ExpiryConfig(dispatch_policy.cfg.l0_max_age_min, dispatch_policy.funnel)
        self.tz_offset_hours = tz_offset_hours
        self._record_execution = record_execution_fn
        self.direct_notifier = direct_notifier

    def _find_result_file(self, thought) -> Path | None:
        if thought.attempts > 0:
            for ext in (".json", ".md"):
                cand = self.results_dir / f"{thought.id}-a{thought.attempts}{ext}"
                if cand.is_file():
                    return cand
        # Legacy/unattempted compatibility only if not previously reaped for an earlier attempt
        if thought.result_attempt < 0:
            for ext in (".json", ".md"):
                cand = self.results_dir / f"{thought.id}{ext}"
                if cand.is_file():
                    return cand
        return None

    def reap_results(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        self.results_dir.mkdir(parents=True, exist_ok=True)
        active = self.thoughts.list_active()
        changed: list[Any] = []
        completed_count = 0
        expired_leases = 0

        for t in active:
            if t.is_observation or t.status == ThoughtStatus.DORMANT or t.status in RESOLVED_STATUSES:
                continue
            rfile = self._find_result_file(t)
            if rfile is not None:
                parsed = parse_result_file(t.id, rfile)
                if parsed and (t.result_attempt != t.attempts or t.result_sig != parsed.sig):
                    t.result_path = parsed.raw_path
                    t.result_sig = parsed.sig
                    t.result_attempt = t.attempts
                    if parsed.outcome == Outcome.DONE:
                        transition(t, ThoughtStatus.DONE, now, "")
                    elif parsed.outcome == Outcome.BLOCKED:
                        t.approved = False
                        t.notified = False
                        transition(t, ThoughtStatus.AWAITING, now, "执行卡住，待处理")
                    elif parsed.outcome == Outcome.FAILED:
                        max_att = 1 if t.level == Level.L0 else self.dispatch_policy.cfg.max_attempts
                        if t.attempts >= max_att:
                            reason = "L0 执行失败（不重试）" if t.level == Level.L0 else "执行失败两次"
                            transition(t, ThoughtStatus.DROPPED, now, reason)
                        else:
                            transition(t, ThoughtStatus.PENDING, now, "执行失败，待重试")
                    changed.append(t)
                    completed_count += 1
                    if self._record_execution is not None:
                        self._record_execution(
                            t.id,
                            t.attempts,
                            parsed.outcome.value,
                            parsed.summary,
                            parsed.message_id,
                            parsed.raw_path,
                            now,
                        )
                    self.events.publish(
                        ThoughtCompleted(
                            ts=now,
                            thought_id=t.id,
                            outcome=parsed.outcome.value,
                            status=t.status.value,
                        )
                    )
                    continue

            if t.status == ThoughtStatus.EXECUTING and t.lease_until > 0 and now > t.lease_until:
                max_att = 1 if t.level == Level.L0 else self.dispatch_policy.cfg.max_attempts
                if t.attempts >= max_att:
                    reason = (
                        "L0 租约过期，防止重复发送"
                        if t.level == Level.L0
                        else "执行失败两次（租约过期）"
                    )
                    transition(t, ThoughtStatus.DROPPED, now, reason)
                else:
                    transition(t, ThoughtStatus.PENDING, now, "租约过期，待重试")
                changed.append(t)
                expired_leases += 1
                self.events.publish(
                    LeaseExpired(
                        ts=now,
                        thought_id=t.id,
                        attempts=t.attempts,
                        new_status=t.status.value,
                    )
                )

        expired = evaluate_expiry(active, now, self.expiry_cfg)
        for t in expired:
            self.events.publish(ThoughtFiltered(
                ts=now, thought_id=t.id, level=t.level.value,
                status=t.status.value, reason=t.status_reason,
            ))
            if t not in changed:
                changed.append(t)

        if changed:
            self.thoughts.save_many(changed)
            self.projector.render_active(self.thoughts.list_active())

        return {
            "ok": True,
            "completed": completed_count,
            "expired_leases": expired_leases,
            "expired_ttl": len(expired),
        }

    def maybe_dispatch(
        self,
        *,
        now_ms: int | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        day = day_key(now, self.tz_offset_hours)
        horizon_ms = self.dispatch_policy.cfg.recent_dedupe_days * 86_400_000
        control = self.states.load_control()
        dispatch_state = self.states.load_dispatch(day, horizon_ms, now)
        active = self.thoughts.list_active()
        last_active = int(self.conversation.get_last_owner_active_ms() or 0)

        decision = self.dispatch_policy.select(
            now_ms=now,
            control=control,
            dispatch_state=dispatch_state,
            active_thoughts=active,
            last_owner_active_ms=last_active,
        )
        details = (
            {"funnel": self.dispatch_policy.snapshot(active, dispatch_state, now)}
            if dry_run else {}
        )
        if not decision.fire or decision.thought is None:
            return {"fire": False, "reason": decision.reason, **details}

        pick = decision.thought
        direct = self.direct_notifier if pick.level == Level.L0 else None
        if not direct and not self.prompt_path.is_file():
            return {"fire": False, "reason": "prompt_missing", **details}
        template = "" if direct else self.prompt_path.read_text(encoding="utf-8").strip()
        if not direct and not template:
            return {"fire": False, "reason": "prompt_empty", **details}

        next_attempt = pick.attempts + 1
        result_path = self.results_dir / f"{pick.id}-a{next_attempt}.json"
        model = None if direct else self.runtime.preferred_model()

        if dry_run:
            return {
                "fire": True,
                "dry_run": True,
                **details,
                "thought_id": pick.id,
                "level": pick.level.value,
                "model": model,
            }

        self.results_dir.mkdir(parents=True, exist_ok=True)
        prompt = render_template(
            template,
            {
                "ID": pick.id,
                "LEVEL": pick.level.value,
                "DATE": pick.date,
                "SOURCE": pick.source or "未知",
                "CONTENT": pick.content,
                "RESULT_PATH": str(result_path),
                "OWNER_ID": self.identity.owner_id,
                "OWNER_NAME": self.identity.owner_name,
                "AGENT_NAME": self.identity.agent_name,
                "CHANNEL": self.identity.channel,
                "BANK_PATH": str(self.bank_path),
                "MIND_BIN": str(self.mind_bin),
            },
        )

        if not direct and not self.runtime.dispatch_exec(pick.id, prompt, model):
            return {"fire": False, "reason": "dispatch_failed"}

        transition(pick, ThoughtStatus.EXECUTING, now, "执行中")
        pick.attempts += 1
        pick.lease_until = now + self.dispatch_policy.cfg.lease_min * 60_000
        pick.last_attempt_at = now

        dispatch_state.exec_count += 1
        if pick.level == Level.L0:
            dispatch_state.l0_count += 1
            dispatch_state.last_l0_at = now
        else:
            if pick.level == Level.L1:
                dispatch_state.l1_count += 1
            dispatch_state.task_count += 1
            dispatch_state.last_task_at = now
        dispatch_state.last_exec_at = now
        dispatch_state.recent_executed.append({
            "id": pick.id,
            "text": normalize_text(pick.content),
            "ts": now,
        })
        dispatch_state.updated_at = now
        self.states.save_dispatch(dispatch_state, thought=pick)
        self.projector.render_active(self.thoughts.list_active())

        self.events.publish(
            ThoughtDispatched(
                ts=now,
                thought_id=pick.id,
                level=pick.level.value,
                attempt=pick.attempts,
            )
        )
        # The executing lease and one allowed attempt are durable before this side effect.
        if direct is not None:
            try:
                receipt = direct.send(pick.content)
                message_id = receipt.message_id if receipt.ok else None
            except Exception:
                message_id = None
            atomic_write(result_path, json.dumps({
                "outcome": "done" if message_id else "blocked",
                "summary": "已收到消息回执" if message_id else "投递未确认，不重发",
                "message_id": message_id,
            }, ensure_ascii=False))
        return {
            "fire": True,
            "thought_id": pick.id,
            "level": pick.level.value,
            "attempt": pick.attempts,
            "model": model,
        }
