"""Application service for ideation pulse scheduling and inbox ingestion."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from mind.application.perception_service import PerceptionService
from mind.domain.events import (
    EventBus,
    PulseEvaluated,
    PulseFired,
    ThoughtFiltered,
    ThoughtIngested,
    ThoughtResonated,
)
from mind.domain.models import (
    Level,
    PromptIdentity,
    RawThought,
    Thought,
    ThoughtStatus,
    make_thought_id,
)
from mind.domain.policies.filters import FilterPipeline, ttl_ms
from mind.domain.policies.rhythm import RhythmPolicy
from mind.domain.policies.time_window import day_key
from mind.domain.ports import (
    AgentRuntime,
    BankViewProjector,
    Clock,
    ConversationSource,
    PerceptRepository,
    StateRepository,
    ThoughtRepository,
)
from mind.shared.templates import render_template

_RE_FENCE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL | re.IGNORECASE)


def _parse_inbox_payload(raw: str) -> list[RawThought]:
    text = (raw or "").strip()
    m = _RE_FENCE.match(text)
    if m:
        text = m.group(1).strip()
    data = json.loads(text)
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        raw_thoughts = data.get("thoughts")
        if raw_thoughts is None:
            rows = []
        elif isinstance(raw_thoughts, list):
            rows = raw_thoughts
        else:
            raise ValueError("thoughts field must be a list")
    else:
        raise ValueError("inbox JSON must be object or list")

    items: list[RawThought] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        lvl_str = str(row.get("level") or "L1").strip().upper()
        if lvl_str not in ("L0", "L1", "L2", "L3"):
            continue
        content = str(row.get("content") or row.get("text") or "").strip()
        if not content:
            continue
        source = str(row.get("source") or "").strip()
        pids_raw = row.get("percept_ids")
        if pids_raw is None:
            pids_raw = []
        elif not isinstance(pids_raw, list):
            raise ValueError("percept_ids must be a list")
        pids = tuple(str(p).strip() for p in pids_raw if str(p).strip())
        items.append(
            RawThought(
                level=Level(lvl_str),
                content=content,
                source=source,
                percept_ids=pids,
            )
        )
    return items


class IdeationService:
    def __init__(
        self,
        *,
        clock: Clock,
        thoughts: ThoughtRepository,
        percepts: PerceptRepository,
        states: StateRepository,
        runtime: AgentRuntime,
        projector: BankViewProjector,
        perception: PerceptionService,
        conversation: ConversationSource,
        rhythm_policy: RhythmPolicy,
        filter_pipeline: FilterPipeline,
        events: EventBus,
        prompt_path: Path,
        inbox_dir: Path,
        ttl_hours: dict[Level, int],
        identity: PromptIdentity = PromptIdentity(),
        bank_path: Path | None = None,
        mind_bin: Path | None = None,
        resonance_done_days: int = 7,
        tz_offset_hours: int = 8,
    ) -> None:
        self.clock = clock
        self.thoughts = thoughts
        self.percepts = percepts
        self.states = states
        self.runtime = runtime
        self.projector = projector
        self.perception = perception
        self.conversation = conversation
        self.rhythm_policy = rhythm_policy
        self.filter_pipeline = filter_pipeline
        self.events = events
        self.prompt_path = Path(prompt_path)
        self.inbox_dir = Path(inbox_dir)
        self.ttl_hours = ttl_hours
        self.identity = identity
        self.bank_path = Path(bank_path) if bank_path is not None else Path("thought-bank.md")
        self.mind_bin = Path(mind_bin) if mind_bin is not None else Path("mind")
        self.resonance_done_days = resonance_done_days
        self.tz_offset_hours = tz_offset_hours

    def _active_summary(self) -> str:
        active = self.thoughts.list_active()
        pending = [t for t in active if t.status == ThoughtStatus.PENDING]
        awaiting = [t for t in active if t.status == ThoughtStatus.AWAITING]
        lines = [f"待执行 {len(pending)} 条，待批准 L2 {len(awaiting)} 条"]
        for t in pending[-5:]:
            lines.append(f"- [{t.level.value}] {t.content[:70]}")
        return "\n".join(lines)

    def _format_percepts_block(self, now_ms: int, bundle) -> str:
        sections: list[str] = []
        recent_ext = list(bundle.external_percepts)
        if not recent_ext:
            # Show non-expired recent external percepts for gentle ambient continuity
            recent_ext = [
                p
                for p in self.percepts.list_recent(now_ms, limit=5)
                if p.kind.value == "external"
            ]
        if recent_ext:
            lines = [f"- [{p.id}] ({p.sense}) {p.summary}" for p in recent_ext[:5]]
            sections.append("外部轻量感知：\n" + "\n".join(lines))
        else:
            sections.append("外部轻量感知：（本次未抽样外部线索）")
        if bundle.memory_glimpse_text:
            sections.append("近期记忆片段：\n" + bundle.memory_glimpse_text)
        return "\n\n".join(sections)

    def maybe_pulse(
        self,
        *,
        now_ms: int | None = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        day = day_key(now, self.tz_offset_hours)
        control = self.states.load_control()
        rhythm = self.states.load_rhythm(day)
        last_active = int(self.conversation.get_last_owner_active_ms() or 0)

        decision = self.rhythm_policy.evaluate(
            now_ms=now,
            control=control,
            rhythm=rhythm,
            last_owner_active_ms=last_active,
            force=force,
        )
        if not decision.fire:
            if not dry_run and decision.next_pulse_at is not None:
                rhythm.next_pulse_at = decision.next_pulse_at
                self.states.save_rhythm(rhythm)
            self.events.publish(PulseEvaluated(ts=now, fire=False, reason=decision.reason))
            return {"fire": False, "reason": decision.reason}

        if not self.prompt_path.is_file():
            self.events.publish(PulseEvaluated(ts=now, fire=False, reason="prompt_missing"))
            return {"fire": False, "reason": "prompt_missing"}
        template = self.prompt_path.read_text(encoding="utf-8").strip()
        if not template:
            self.events.publish(PulseEvaluated(ts=now, fire=False, reason="prompt_empty"))
            return {"fire": False, "reason": "prompt_empty"}

        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        run_id = str(now)
        inbox_file = self.inbox_dir / f"{run_id}.json"
        model = self.runtime.preferred_model()

        if dry_run:
            return {
                "fire": True,
                "dry_run": True,
                "run_id": run_id,
                "model": model,
                "inbox_path": str(inbox_file),
            }

        bundle = self.perception.perceive(now_ms=now)
        prompt = render_template(
            template,
            {
                "RUN_ID": run_id,
                "INBOX_PATH": str(inbox_file),
                "DIRECTION": control.direction or "（无）",
                "ACTIVE_SUMMARY": self._active_summary(),
                "RECENT_CHAT": bundle.recent_chat_text,
                "PERCEPTS": self._format_percepts_block(now, bundle),
                "OWNER_NAME": self.identity.owner_name,
                "AGENT_NAME": self.identity.agent_name,
                "OWNER_ID": self.identity.owner_id,
                "CHANNEL": self.identity.channel,
                "BANK_PATH": str(self.bank_path),
                "MIND_BIN": str(self.mind_bin),
            },
        )

        if not self.runtime.dispatch_think(run_id, prompt, model):
            rhythm.next_pulse_at = now + self.rhythm_policy.cfg.retry_min * 60_000
            self.states.save_rhythm(rhythm)
            self.events.publish(PulseEvaluated(ts=now, fire=False, reason="dispatch_failed"))
            return {"fire": False, "reason": "dispatch_failed"}

        rhythm.fire_count += 1
        rhythm.last_pulse_at = now
        rhythm.next_pulse_at = decision.next_pulse_at or self.rhythm_policy.next_pulse_after(now)
        if model:
            rhythm.synced_model = model
        self.states.save_rhythm(rhythm)

        self.events.publish(
            PulseFired(
                ts=now,
                run_id=run_id,
                fire_count=rhythm.fire_count,
                next_pulse_at=rhythm.next_pulse_at,
                model=model,
                percept_count=len(bundle.external_percepts),
            )
        )
        return {
            "fire": True,
            "run_id": run_id,
            "fire_count": rhythm.fire_count,
            "next_pulse_at": rhythm.next_pulse_at,
            "model": model,
            "external_percepts": len(bundle.external_percepts),
        }

    def ingest_inbox(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        processed_dir = self.inbox_dir / "processed"
        failed_dir = self.inbox_dir / "failed"
        processed_dir.mkdir(parents=True, exist_ok=True)
        failed_dir.mkdir(parents=True, exist_ok=True)

        files = sorted(p for p in self.inbox_dir.glob("*.json") if p.is_file())
        if not files:
            return {"ok": True, "files": 0, "total": 0, "accepted": 0}

        done_since = now - self.resonance_done_days * 86_400_000
        candidates = self.thoughts.list_resonance_candidates(done_since)
        today = day_key(now, self.tz_offset_hours)

        total_count = 0
        accepted_count = 0
        dup_count = 0
        dropped_count = 0
        awaiting_count = 0
        files_ok = 0
        files_failed = 0
        any_changed = False

        processed_marker = self.states.get_json("processed_inbox", {})
        processed_files: list[str] = list(processed_marker.get("files") or [])
        processed_set = set(processed_files)

        for fpath in files:
            if fpath.name in processed_set:
                try:
                    shutil.move(str(fpath), str(processed_dir / fpath.name))
                except OSError:
                    pass
                continue
            run_id = fpath.stem
            try:
                raw_items = _parse_inbox_payload(fpath.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
                shutil.move(str(fpath), str(failed_dir / fpath.name))
                files_failed += 1
                continue

            to_save: list[Thought] = []
            staged_by_id: dict[str, Thought] = {}
            file_accepted = 0
            file_dup = 0
            file_dropped = 0
            file_awaiting = 0
            for raw in raw_items:
                total_count += 1
                tid = make_thought_id(today, raw.content)
                existing = staged_by_id.get(tid) or self.thoughts.get(tid)
                if existing is not None:
                    existing.seen_count += 1
                    existing.last_seen_at = now
                    existing.updated_at = now
                    if tid not in staged_by_id:
                        to_save.append(existing)
                        staged_by_id[tid] = existing
                    dup_count += 1
                    file_dup += 1
                    any_changed = True
                    self.events.publish(
                        ThoughtResonated(
                            ts=now,
                            thought_id=tid,
                            canonical_id=tid,
                            seen_count=existing.seen_count,
                        )
                    )
                    continue

                thought = Thought(
                    id=tid,
                    date=today,
                    level=raw.level,
                    content=raw.content,
                    source=raw.source,
                    status=ThoughtStatus.PENDING,
                    created_at=now,
                    updated_at=now,
                    last_seen_at=now,
                    expires_at=now + ttl_ms(raw.level, self.ttl_hours),
                    percept_ids=raw.percept_ids,
                )
                decision, canonical = self.filter_pipeline.apply(thought, candidates, now)
                to_save.append(thought)
                staged_by_id[tid] = thought
                any_changed = True

                if canonical is not None:
                    if canonical not in to_save:
                        to_save.append(canonical)
                    self.events.publish(
                        ThoughtResonated(
                            ts=now,
                            thought_id=thought.id,
                            canonical_id=canonical.id,
                            seen_count=canonical.seen_count,
                        )
                    )
                if decision is not None:
                    self.events.publish(
                        ThoughtFiltered(
                            ts=now,
                            thought_id=thought.id,
                            level=thought.level.value,
                            status=thought.status.value,
                            reason=thought.status_reason,
                        )
                    )
                    if thought.status == ThoughtStatus.DUPLICATE:
                        dup_count += 1
                        file_dup += 1
                    elif thought.status == ThoughtStatus.DROPPED:
                        dropped_count += 1
                        file_dropped += 1
                    elif thought.status == ThoughtStatus.AWAITING:
                        awaiting_count += 1
                        file_awaiting += 1
                else:
                    accepted_count += 1
                    file_accepted += 1
                    candidates.append(thought)

            if to_save:
                self.thoughts.save_many(to_save)
            if fpath.name not in processed_set:
                processed_files.append(fpath.name)
            try:
                shutil.move(str(fpath), str(processed_dir / fpath.name))
            except OSError:
                pass
            still_present = {p.name for p in self.inbox_dir.glob("*.json") if p.is_file()}
            unarchived = [name for name in processed_files if name in still_present]
            archived_hist = [name for name in processed_files if name not in still_present][-200:]
            processed_files = unarchived + archived_hist
            processed_set = set(processed_files)
            self.states.set_json("processed_inbox", {"files": processed_files})
            files_ok += 1
            self.events.publish(
                ThoughtIngested(
                    ts=now,
                    run_id=run_id,
                    total=len(raw_items),
                    accepted=file_accepted,
                    duplicate=file_dup,
                    dropped=file_dropped,
                    awaiting=file_awaiting,
                )
            )

        if any_changed:
            self.projector.render_active(self.thoughts.list_active())

        return {
            "ok": True,
            "files": files_ok,
            "files_failed": files_failed,
            "total": total_count,
            "accepted": accepted_count,
            "duplicate": dup_count,
            "dropped": dropped_count,
            "awaiting": awaiting_count,
        }
