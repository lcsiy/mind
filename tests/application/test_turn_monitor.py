"""Async outcomes, persisted streaks, and alert safety using synthetic host results."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from mind.application.turn_monitor import TurnMonitor, turn_summary
from mind.domain.events import EventBus
from mind.infrastructure.persistence.sqlite_store import SqliteStore
from tests.fakes import FakeClock, FakeNotifier, ts


class TestTurnMonitor(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.states = SqliteStore(self.path / "test.db")
        self.notifier = FakeNotifier()
        self.now = ts(10)
        self.answers = {}
        self.receipts = Mock(
            side_effect=lambda ids: {k: v for k, v in self.answers.items() if k in ids}
        )
        self.events = EventBus()
        self.monitor = self.reload_monitor()

    def reload_monitor(self):
        return TurnMonitor(
            self.states,
            self.events,
            FakeClock(self.now),
            self.receipts,
            self.path,
            self.notifier,
            8,
        )

    def submit(self, key, kind="think", accepted=True):
        self.monitor.submitted(kind, key, "job-" + key, 0, 60, True, accepted)

    def summary(self):
        return turn_summary(self.states, "2026-12-12")

    def test_no_output_timeout_and_real_empty_input(self):
        self.submit("a")
        self.answers["job-a"] = "ok"
        self.monitor.reconcile(self.now + 30000)
        self.assertEqual(self.summary()["pending"], 1)
        self.reload_monitor().reconcile(self.now + 120000)
        self.assertEqual(self.summary()["latest"]["think"]["reason"], "missing_output")
        self.assertEqual(self.receipts.call_count, 1)
        self.submit("b")
        self.answers["job-b"] = "ok"
        self.states.set_json("processed_inbox", {"files": ["b.json"], "intake": {"total": 0}})
        self.reload_monitor().reconcile(self.now + 121000)
        self.assertEqual(
            self.summary()["today"]["think"], {"submitted": 2, "timeout": 1, "succeeded": 1}
        )
        self.assertEqual(self.summary()["pending"], 0)

    def test_paused_failure_alert_is_durable_and_once_per_streak(self):
        control = self.states.load_control()
        control.paused = True
        self.states.save_control(control)
        for key in ("1", "2"):
            self.submit(key)
            self.answers["job-" + key] = "tool_policy"
            self.reload_monitor().reconcile(self.now)
        self.assertFalse(self.notifier.sent)
        control.paused = False
        self.states.save_control(control)
        self.reload_monitor().reconcile(self.now)
        self.assertEqual(len(self.notifier.sent), 1)
        self.submit("3", accepted=False)
        self.monitor.reconcile(self.now)
        self.assertEqual(len(self.notifier.sent), 1)
        self.submit("4")
        self.answers["job-4"] = "ok"
        self.states.set_json("processed_inbox", {"files": ["4.json"]})
        self.monitor.reconcile(self.now)
        self.assertEqual(self.summary()["consecutive_failures"]["think"], 0)
        self.submit("5", accepted=False)
        self.submit("6", accepted=False)
        self.monitor.reconcile(self.now)
        self.assertEqual(len(self.notifier.sent), 2)
        self.assertNotIn("job-", str(self.notifier.sent))

    def test_report_and_review_are_cancelled_on_host_error(self):
        for kind, field, match in (
            ("report", "report_draft", "day"),
            ("review", "video_review", "id"),
        ):
            self.submit(kind, kind)
            self.states.set_json(field, {match: kind, "status": "waiting"})
            self.answers["job-" + kind] = "tool_policy"
            self.monitor.reconcile(self.now)
            self.assertEqual(self.states.get_json(field)["status"], "failed")
            self.assertEqual(self.summary()["latest"][kind]["reason"], "tool_policy")
        self.assertFalse(self.notifier.sent)

    def test_unavailable_host_and_terminal_status(self):
        self.submit("r")
        self.receipts.side_effect = RuntimeError("synthetic secret")
        self.monitor.reconcile(self.now)
        self.assertEqual(self.summary()["pending"], 1)
        self.monitor.reconcile(self.now + 130000)
        self.monitor.reconcile(self.now + 140000)
        self.assertEqual(self.summary()["today"]["think"]["timeout"], 1)
        self.assertNotIn("synthetic", str(self.summary()))
        self.assertFalse(turn_summary(self.states, "2026-12-13")["today"])

    def test_early_artifact_waits_for_host_completion(self):
        self.submit("early")
        self.states.set_json("processed_inbox", {"files": ["early.json"]})
        self.monitor.reconcile(self.now + 30000)
        self.assertEqual(self.summary()["pending"], 1)
        self.answers["job-early"] = "host_error"
        self.reload_monitor().reconcile(self.now + 60000)
        self.assertEqual(self.summary()["latest"]["think"]["status"], "failed")
        self.assertEqual(self.summary()["pending"], 0)

    def test_valid_artifact_survives_unavailable_receipt_history(self):
        self.submit("early")
        self.states.set_json("processed_inbox", {"files": ["early.json"]})
        self.monitor.reconcile(self.now + 120001)
        self.assertEqual(self.summary()["latest"]["think"]["reason"], "artifact_only")
        self.assertEqual(self.summary()["latest"]["think"]["status"], "timeout")
