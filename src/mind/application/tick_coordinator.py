"""Unified 60s tick coordinator driving all Mind lifecycle stages."""
from __future__ import annotations

import contextlib
import fcntl
import os
import time
from pathlib import Path
from typing import Any

from mind.application.approval_service import ApprovalService
from mind.application.dispatch_service import DispatchService
from mind.application.exploration_service import ExplorationService
from mind.application.ideation_service import IdeationService
from mind.application.maintenance_service import MaintenanceService
from mind.application.report_service import ReportService
from mind.application.turn_monitor import TurnMonitor
from mind.domain.policies.time_window import TimeWindow, day_key, time_reached
from mind.domain.ports import Clock, StateRepository


@contextlib.contextmanager
def file_lock(lock_path: Path):
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+", encoding="utf-8")
    deadline = time.time() + 10
    while True:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.time() > deadline:
                f.close()
                raise RuntimeError("mind tick lock timeout")
            time.sleep(0.1)
    try:
        f.seek(0)
        f.truncate()
        f.write(str(os.getpid()))
        f.flush()
        yield
    finally:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


class TickCoordinator:
    def __init__(
        self,
        *,
        clock: Clock,
        states: StateRepository,
        ideation: IdeationService,
        dispatch: DispatchService,
        approval: ApprovalService,
        maintenance: MaintenanceService,
        report: ReportService,
        lock_path: Path,
        pulse_window: TimeWindow,
        exploration: ExplorationService | None = None,
        monitor: TurnMonitor | None = None,
        compact_time: str = "03:05",
        cleanup_time: str = "03:10",
        ledger_time: str = "21:30",
        report_time: str = "21:35",
        morning_sweep_hours: int = 24,
        tz_offset_hours: int = 8,
    ) -> None:
        self.clock = clock
        self.states = states
        self.ideation = ideation
        self.dispatch = dispatch
        self.approval = approval
        self.maintenance = maintenance
        self.report = report
        self.lock_path = Path(lock_path)
        self.monitor = monitor
        self.exploration = exploration
        self.pulse_window = pulse_window
        self.compact_time = compact_time
        self.cleanup_time = cleanup_time
        self.ledger_time = ledger_time
        self.report_time = report_time
        self.morning_sweep_hours = morning_sweep_hours
        self.tz_offset_hours = tz_offset_hours

    @contextlib.contextmanager
    def _lock(self):
        with file_lock(self.lock_path):
            yield

    def _run_daily_schedules(self, now: int) -> dict[str, Any]:
        today = day_key(now, self.tz_offset_hours)
        sched = self.states.get_json("schedule_runs", {})
        out: dict[str, Any] = {}
        dirty = False

        def run_guarded(key: str, fn) -> tuple[bool, Any]:
            try:
                return True, fn()
            except Exception as exc:
                out[key] = {"ok": False, "error": str(exc)}
                return False, None

        ok, result = run_guarded("draft", lambda: self.report.collect_draft(now))
        if ok and result:
            out["draft"] = result

        maint_end = self.pulse_window.start
        if (
            TimeWindow(self.compact_time, maint_end, self.tz_offset_hours).contains(now)
            and sched.get("last_compact_day") != today
        ):
            ok, res = run_guarded("compact", lambda: self.maintenance.compact(now_ms=now))
            if ok:
                out["compact"] = res
                sched["last_compact_day"] = today
                dirty = True

        if (
            TimeWindow(self.cleanup_time, maint_end, self.tz_offset_hours).contains(now)
            and sched.get("last_cleanup_day") != today
        ):
            ok, res = run_guarded("cleanup", lambda: self.maintenance.cleanup(now_ms=now))
            if ok:
                out["cleanup"] = res
                if not isinstance(res, dict) or res.get("ok", True):
                    sched["last_cleanup_day"] = today
                    dirty = True

        rhythm = self.states.load_rhythm(today)
        if self.pulse_window.contains(now) and rhythm.last_sweep_day != today:
            ok, res = run_guarded(
                "morning_sweep",
                lambda: self.maintenance.morning_sweep(
                    hours=self.morning_sweep_hours, now_ms=now
                ),
            )
            if ok:
                out["morning_sweep"] = res
                rhythm.last_sweep_day = today
                self.states.save_rhythm(rhythm)

        if (
            time_reached(now, self.ledger_time, self.tz_offset_hours)
            and sched.get("last_ledger_day") != today
        ):
            ok, res = run_guarded("ledger", lambda: self.report.generate_ledger(now_ms=now))
            if ok:
                out["ledger"] = res
                sched["last_ledger_day"] = today
                dirty = True

        if (
            time_reached(now, self.report_time, self.tz_offset_hours)
            and sched.get("last_report_day") != today
        ):
            ok, res = run_guarded("report", lambda: self.report.dispatch_report(now_ms=now))
            if ok and res is not None:
                out["report"] = res
                if res.get("fire") or res.get("reason") in ("paused", "already_dispatched"):
                    sched["last_report_day"] = today
                    dirty = True

        if dirty:
            self.states.set_json("schedule_runs", sched, now_ms=now)
        return out

    def tick(self, *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else self.clock.now_ms()
        with self._lock():
            if self.monitor:
                self.monitor.reconcile(now)
            schedules = self._run_daily_schedules(now)
            reap = self.dispatch.reap_results(now_ms=now)
            ingest = self.ideation.ingest_inbox(now_ms=now)
            pulse = self.ideation.maybe_pulse(now_ms=now)
            dispatch = self.dispatch.maybe_dispatch(now_ms=now)
            ask = self.approval.maybe_ask(now_ms=now)
            review = None
            if self.exploration is not None:
                busy = any(x.get("fire") for x in (pulse, dispatch, ask)) or "report" in schedules
                try:
                    review = self.exploration.tick(now, busy=busy)
                except Exception:
                    # The optional plugin must never discard completed tick results.
                    review = "failed"
            if self.monitor:
                self.monitor.reconcile(now, poll=False)
            return {
                "ok": True,
                "exploration": review,
                "ts": now,
                "schedules": schedules,
                "reap": reap,
                "ingest": ingest,
                "pulse": pulse,
                "dispatch": dispatch,
                "ask": ask,
            }
