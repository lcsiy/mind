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
        job_prefixes: tuple[str, ...] = ("mind-run-",),
        named_sessions: tuple[str, ...] = ("agent:main:mind-think", "agent:main:mind-ask"),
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
        self.job_prefixes = job_prefixes
        self.named_sessions = named_sessions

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
                    f"{hours}h 没等到他抬头，自查收走",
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
        removed = self.runtime.cleanup_stale_jobs(
            self.job_prefixes, self.stale_job_ms, now
        )
        reset_sessions = self.runtime.reset_sessions(self.named_sessions)
        self.events.publish(
            MaintenanceCompleted(
                ts=now,
                action="cleanup",
                count=len(removed),
                detail=f"reset_sessions={len(reset_sessions)}",
            )
        )
        return {
            "ok": True,
            "removed": removed,
            "reset_sessions": reset_sessions,
        }
