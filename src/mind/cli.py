"""Command-line interface for the Mind system."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mind.application.ideation_service import daily_intake
from mind.application.tick_coordinator import file_lock
from mind.application.turn_monitor import turn_summary
from mind.bootstrap import build_container
from mind.domain.models import ThoughtStatus
from mind.domain.policies.time_window import day_key


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mind", description="AI Self-Driving Mind CLI")
    p.add_argument("--config", default=None, help="Path to mind.toml")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("tick", help="Run unified 60s lifecycle tick")

    pl = sub.add_parser("pulse", help="Evaluate or force an ideation pulse")
    pl.add_argument("--force", action="store_true")
    pl.add_argument("--dry-run", action="store_true")

    pc = sub.add_parser("perceive", help="Run world perception senses")
    pc.add_argument("--sense", default=None, help="Specific sense name to trigger")

    dp = sub.add_parser("dispatch", help="Evaluate or dry-run execution dispatch")
    dp.add_argument("--dry-run", action="store_true")

    ak = sub.add_parser("ask", help="Evaluate or dry-run L2 approval ask")
    ak.add_argument("--dry-run", action="store_true")

    sub.add_parser("ingest", help="Ingest pending inbox JSON files")
    sub.add_parser("reap", help="Reap execution results and expired leases")
    sub.add_parser("ledger", help="Generate daily ledger report")

    rp = sub.add_parser("report", help="Dispatch daily narrative report")
    rp.add_argument("--force", action="store_true")
    rp.add_argument("--dry-run", action="store_true")

    sub.add_parser("compact", help="Archive resolved thoughts and prune old vectors")
    sub.add_parser("cleanup", help="Run host runtime maintenance cleanup")

    ms = sub.add_parser("morning-sweep", help="Drop stale unactioned thoughts")
    ms.add_argument("--hours", type=int, default=24)
    ms.add_argument("--dry-run", action="store_true")

    sub.add_parser("status", help="Show current system status")
    sub.add_parser("senses", help="List registered senses")

    ap = sub.add_parser("approve", help="Approve an L2 thought")
    ap.add_argument("id")

    dr = sub.add_parser("drop", help="Drop a thought")
    dr.add_argument("id")
    dr.add_argument("reason", nargs="?", default="用户丢弃")

    fb = sub.add_parser("feedback", help="Record up/down feedback")
    fb.add_argument("id")
    fb.add_argument("vote", choices=["up", "down"])

    sl = sub.add_parser("set-level", help="Change thought level")
    sl.add_argument("id")
    sl.add_argument("level", choices=["L0", "L1", "L2", "L3"])

    sub.add_parser("pause", help="Pause autonomous ideation and execution")
    sub.add_parser("resume", help="Resume autonomous ideation and execution")

    di = sub.add_parser("direction", help="Set owner direction hint (empty to clear)")
    di.add_argument("text", nargs="*")

    sd = sub.add_parser("send", help="Send a message to the owner via the configured notifier")
    grp = sd.add_mutually_exclusive_group(required=True)
    grp.add_argument("--message", "-m", default=None)
    grp.add_argument("--file", "-f", default=None)
    grp.add_argument("--stdin", action="store_true")
    sd.add_argument("--dry-run", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        c = build_container(args.config)
        now = c.clock.now_ms()
        tz_h = c.config.mind.timezone_offset_hours
        if args.cmd == "tick":
            out = c.coordinator.tick(now_ms=now)
        elif args.cmd == "pulse":
            with file_lock(c.config.lock_path):
                out = c.ideation.maybe_pulse(now_ms=now, force=args.force, dry_run=args.dry_run)
        elif args.cmd == "perceive":
            bundle = c.perception.perceive(
                force_sense=args.sense,
                include_internal=args.sense is None,
                now_ms=now,
            )
            out = {
                "ok": not bool(bundle.errors),
                "external_percepts": [
                    {"id": p.id, "sense": p.sense, "summary": p.summary}
                    for p in bundle.external_percepts
                ],
                "errors": bundle.errors,
            }
        elif args.cmd == "dispatch":
            with file_lock(c.config.lock_path):
                out = c.dispatch.maybe_dispatch(now_ms=now, dry_run=args.dry_run)
        elif args.cmd == "ask":
            with file_lock(c.config.lock_path):
                out = c.approval.maybe_ask(now_ms=now, dry_run=args.dry_run)
        elif args.cmd == "ingest":
            with file_lock(c.config.lock_path):
                out = c.ideation.ingest_inbox(now_ms=now)
        elif args.cmd == "reap":
            with file_lock(c.config.lock_path):
                out = c.dispatch.reap_results(now_ms=now)
        elif args.cmd == "ledger":
            out = c.report.generate_ledger(now_ms=now)
        elif args.cmd == "report":
            with file_lock(c.config.lock_path):
                out = c.report.dispatch_report(now_ms=now, force=args.force, dry_run=args.dry_run)
        elif args.cmd == "compact":
            with file_lock(c.config.lock_path):
                out = c.maintenance.compact(now_ms=now)
        elif args.cmd == "cleanup":
            with file_lock(c.config.lock_path):
                out = c.maintenance.cleanup(now_ms=now)
        elif args.cmd == "morning-sweep":
            with file_lock(c.config.lock_path):
                out = c.maintenance.morning_sweep(
                    hours=args.hours, dry_run=args.dry_run, now_ms=now
                )
        elif args.cmd == "status":
            today = day_key(now, tz_h)
            active = c.store.list_active()
            counts: dict[str, int] = {}
            for t in active:
                counts[t.status.value] = counts.get(t.status.value, 0) + 1
            pending = [t for t in active if t.status == ThoughtStatus.PENDING]
            oldest = min(pending, key=lambda t: t.created_at) if pending else None
            ctrl = c.store.load_control()
            rhythm = c.store.load_rhythm(today)
            dsp = c.store.load_dispatch(
                today, c.config.dispatch.recent_dedupe_days * 86_400_000, now
            )
            ext_percepts = [
                p
                for p in c.store.list_recent_percepts(now, limit=20)
                if p.kind.value == "external"
            ]
            out = {
                "ok": True,
                "day": today,
                "active": len(active),
                "counts": counts,
                "intake": daily_intake(c.store.get_json("processed_inbox"), today),
                "funnel": c.dispatch.dispatch_policy.snapshot(active, dsp, now),
                "turns": turn_summary(c.store,today),
                "last_prompt_chars": c.store.get_json("pulse_context", {}).get("last", {}).get("chars"),
                "report_draft": c.store.get_json("report_draft", {}).get("status"),
                "video_review": c.store.get_json("video_review", {}).get("status"),
                "similarity": (
                    c.store.get_json("embedding_health", {"status": "unknown"})
                    if c.config.similarity.use_embeddings else {"status": "disabled"}
                ),
                "oldest_pending": (
                    {"id": oldest.id, "date": oldest.date, "content": oldest.content[:60]}
                    if oldest
                    else None
                ),
                "control": {
                    "paused": ctrl.paused,
                    "direction": ctrl.direction,
                    "updated_at": ctrl.updated_at,
                },
                "rhythm": {
                    "fire_count": rhythm.fire_count,
                    "next_pulse_at": rhythm.next_pulse_at,
                    "last_pulse_at": rhythm.last_pulse_at,
                    "synced_model": rhythm.synced_model,
                },
                "dispatch": {
                    "exec_count": dsp.exec_count,
                    "l0_count": dsp.l0_count,
                    "l1_count": dsp.l1_count,
                    "task_count": dsp.task_count,
                    "last_exec_at": dsp.last_exec_at,
                },
                "recent_external_percepts": len(ext_percepts),
            }
        elif args.cmd == "senses":
            out = {
                "ok": True,
                "senses": [
                    {
                        "name": s.name,
                        "kind": s.kind.value,
                        "enabled": s.enabled,
                        "weight": s.weight,
                        "cooldown_min": s.cooldown_ms // 60_000,
                    }
                    for s in c.registry.list_senses()
                ],
            }
        elif args.cmd == "approve":
            with file_lock(c.config.lock_path):
                out = c.approval.approve(args.id, now_ms=now)
        elif args.cmd == "drop":
            with file_lock(c.config.lock_path):
                out = c.approval.drop(args.id, args.reason, now_ms=now)
        elif args.cmd == "feedback":
            with file_lock(c.config.lock_path):
                out = c.approval.feedback(args.id, args.vote, now_ms=now)
        elif args.cmd == "set-level":
            with file_lock(c.config.lock_path):
                out = c.approval.set_level(args.id, args.level, now_ms=now)
        elif args.cmd == "pause":
            with file_lock(c.config.lock_path):
                ctrl = c.store.load_control()
                ctrl.paused = True
                ctrl.updated_at = now
                c.store.save_control(ctrl)
                out = {"ok": True, "paused": True, "direction": ctrl.direction}
        elif args.cmd == "resume":
            with file_lock(c.config.lock_path):
                ctrl = c.store.load_control()
                ctrl.paused = False
                ctrl.updated_at = now
                c.store.save_control(ctrl)
                out = {"ok": True, "paused": False, "direction": ctrl.direction}
        elif args.cmd == "direction":
            with file_lock(c.config.lock_path):
                ctrl = c.store.load_control()
                ctrl.direction = " ".join(args.text).strip()
                ctrl.updated_at = now
                c.store.save_control(ctrl)
                out = {"ok": True, "paused": ctrl.paused, "direction": ctrl.direction}
        elif args.cmd == "send":
            if args.message is not None:
                msg = args.message
            elif args.file is not None:
                msg = Path(args.file).read_text(encoding="utf-8")
            else:
                msg = sys.stdin.read()
            msg = msg.strip()
            if not msg:
                raise ValueError("empty message")
            res = c.notifier.send(msg, dry_run=args.dry_run)
            out = {
                "ok": res.ok,
                "channel": res.channel,
                "message_id": res.message_id,
                "dry_run": res.dry_run,
                "detail": res.detail,
                "error": res.error,
            }
        else:
            raise ValueError(f"unknown command: {args.cmd}")
    except (KeyError, ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1
