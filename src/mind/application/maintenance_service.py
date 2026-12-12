"""Application service for morning sweep, archival compaction, and session/job cleanup."""
from __future__ import annotations

from typing import Any

from mind.domain.events import EventBus, MaintenanceCompleted
from mind.domain.models import ThoughtStatus
from mind.domain.ports import (
    AgentRuntime,
    BankViewProjector,
    Clock,
    ScoringStrategy,
    ThoughtRepository,
)
from mind.domain.state_machine import RESOLVED_STATUSES, transition


class MaintenanceService:
    def __init__(
        self,
        *,
        clock: Clock,
        thoughts: ThoughtRepository,
        runtime: AgentRuntime,
        projector: BankViewProjector,
        scoring: ScoringStrategy,
        events: EventBus,
        max_active_pending: int = 200,
        resonance_done_days: int = 7,
        stale_job_hours: int = 6,
    ) -> None:
        self.clock = clock
        self.thoughts = thoughts
        self.runtime = runtime
        self.projector = projector
        self.scoring = scoring
        self.events = events
        self.max_active_pending = max_active_pending
        self.resonance_done_days = resonance_done_days
        self.stale_job_ms = max(1, stale_job_hours) * 3_600_000

    def morning_sweep(
        self,
        *,
        hours: int = 24,
        dry_run: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        cutoff = now - max(1, hours) * 3_600_000
        candidates = self.thoughts.list_by_status(
            [ThoughtStatus.PENDING, ThoughtStatus.AWAITING]
        )
        stale = [
            t
            for t in candidates
            if not t.approved and not t.feedback and t.created_at <= cutoff
        ]
        stale.sort(key=lambda t: t.created_at)

        if stale and not dry_run:
            for t in stale:
                t.auto_swept = True
                transition(
                    t,
                    ThoughtStatus.DROPPED,
                    now,
                    f"{hours}h 未获响应，自动收起",
                )
            self.thoughts.save_many(stale)
            self.projector.render_active(self.thoughts.list_active())

        ids = [t.id for t in stale]
        if not dry_run:
            self.events.publish(
                MaintenanceCompleted(
                    ts=now,
                    action="morning_sweep",
                    count=len(ids),
                    detail=f"hours={hours}",
                )
            )
        return {
            "ok": True,
            "hours": hours,
            "dry_run": dry_run,
            "dropped": len(ids),
            "ids": ids,
        }

    def compact(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        pending = self.thoughts.list_by_status([ThoughtStatus.PENDING])
        if len(pending) > self.max_active_pending:
            pending.sort(key=lambda t: self.scoring.score(t, now))
            overflow = pending[: len(pending) - self.max_active_pending]
            for t in overflow:
                transition(t, ThoughtStatus.EXPIRED, now, "容量上限")
            self.thoughts.save_many(overflow)

        resolved = [
            t for t in self.thoughts.list_active() if t.status in RESOLVED_STATUSES
        ]
        archive_path: str | None = None
        if resolved:
            archive_path = self.projector.append_archive(resolved, now)
            for t in resolved:
                t.archived = True
                t.archived_at = now
            self.thoughts.save_many(resolved)

        prune_cutoff = now - self.resonance_done_days * 86_400_000
        pruned_vecs = self.thoughts.prune_archived_embeddings(prune_cutoff)
        self.projector.render_active(self.thoughts.list_active())

        self.events.publish(
            MaintenanceCompleted(
                ts=now,
                action="compact",
                count=len(resolved),
                detail=f"pruned_embeddings={pruned_vecs}",
            )
        )
        return {
            "ok": True,
            "archived": len(resolved),
            "pruned_embeddings": pruned_vecs,
            "archive": archive_path,
        }

    def cleanup(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        details = self.runtime.maintenance_cleanup(self.stale_job_ms, now)
        cleanup_ok = bool(details.get("ok", details.get("command_ok", True)))
        removed = list(details.get("removed") or [])
        reset_sessions = list(details.get("reset_sessions") or [])
        self.events.publish(
            MaintenanceCompleted(
                ts=now,
                action="cleanup",
                count=len(removed),
                detail=f"ok={cleanup_ok} reset_sessions={len(reset_sessions)}",
            )
        )
        return {
            **details,
            "ok": cleanup_ok,
        }
