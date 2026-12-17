"""Isolated cost, routing and autonomous video acceptance tests."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mind.bootstrap import build_container
from mind.domain.models import DeliveryResult, ThoughtStatus
from mind.infrastructure.adapters.openclaw.runtime import OpenClawAgentRuntime
from tests.fakes import FakeNotifier, FakeRuntime, ts


class TestBoundedTurns(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, MIND_HOME=str(self.root)))
        prompts = Path(__file__).resolve().parents[2] / "config/prompts"
        cfg = self.root / "sim.toml"
        cfg.write_text(
            f'[mind]\nowner_id="test-owner"\nprompts_dir="{prompts}"\n'
            '[runtime]\nadapter="openclaw"\n[runtime.openclaw]\nbounded_turns=true\n'
            '[notifier]\nadapter="openclaw"\n'
            "[rhythm]\ntrigger_prob=1.0\ngap_jitter_min=0\n"
            "[similarity]\nuse_embeddings=false\n[perception]\nexternal_sample_prob=0.0\n"
            '[senses.bilibili]\ncall_script="call.py"\nuse_mind_interests=true\nauto_browse=true\n'
        )
        self.app = build_container(cfg)
        self.fake = FakeRuntime()
        self.app.maintenance.runtime = self.fake
        self.app.approval.runtime = self.fake
        self.app.ideation.runtime = self.fake
        self.app.report.runtime = self.fake
        self.app.dispatch.runtime = self.fake
        self.notifier = FakeNotifier()
        self.app.dispatch.direct_notifier = self.notifier
        self.app.report.draft_notifier = self.notifier
        self.review = self.app.coordinator.exploration
        self.review.plugin = Mock()
        self.review.reviewer = Mock()
        self.review.reviewer.preferred_model.return_value = "test"
        self.bv = "BV1234567890"
        self.review.plugin.prepare.return_value = [
            {"bvid": self.bv, "title": "观测", "excerpt": "星云观测条件与具体方法" * 120}
        ]
        self.review.plugin.share.return_value = True

    def pulse(self, now, thoughts=None):
        result = self.app.ideation.maybe_pulse(now_ms=now)
        self.assertTrue(result["fire"], result)
        (self.app.config.inbox_dir / f"{now}.json").write_text(
            json.dumps(
                {
                    "thoughts": thoughts or [],
                    "public_interests": [{"topic": "星云观测", "origin": "self", "explore": True}],
                }
            )
        )
        self.app.ideation.ingest_inbox(now_ms=now + 60000)

    def test_isolated_cli_and_unchanged(self):
        rt = self.app.runtime
        self.assertIsInstance(rt, OpenClawAgentRuntime)
        with patch.object(rt.cli, "run") as run:
            rt.dispatch_think("1", "hello", "primary")
            rt.dispatch_report("day", "text", "primary")
            rt.dispatch_review("2", "evidence", "primary")
            for call in run.call_args_list:
                args = call.args
                self.assertNotIn("--tools", args)
                self.assertIn("--light-context", args)
                self.assertIn("--no-deliver", args)
                for flag, val in (
                    ("--session", "isolated"),
                    ("--model", "primary"),
                ):
                    self.assertEqual(args[args.index(flag) + 1], val)
        self.pulse(ts(10))
        self.assertEqual(self.app.ideation.maybe_pulse(now_ms=ts(11))["reason"], "unchanged")
        self.pulse(ts(12))
        self.assertEqual(len(self.fake.think_calls), 2)
        self.assertTrue(self.app.ideation.maybe_pulse(now_ms=ts(12, 1), force=True)["fire"])

    def test_direct_and_dry_run(self):
        self.pulse(ts(10), [{"level": "L0", "content": "今天很晴朗"}])
        self.app.dispatch.maybe_dispatch(now_ms=ts(10, 2), dry_run=True)
        self.assertFalse(self.notifier.sent)
        self.app.dispatch.maybe_dispatch(now_ms=ts(10, 2))
        self.assertFalse(self.fake.exec_calls)
        self.app.dispatch.maybe_dispatch(now_ms=ts(10, 3))
        self.app.dispatch.reap_results(now_ms=ts(10, 3))
        self.assertEqual(self.notifier.sent, [("今天很晴朗", False)])
        self.assertEqual(len(self.app.store.list_by_status([ThoughtStatus.DONE])), 1)

    def test_missing_receipt_never_retries(self):
        self.pulse(ts(10), [{"level": "L0", "content": "天气变了"}])
        with patch.object(self.notifier, "send", return_value=DeliveryResult(ok=True)) as send:
            self.app.dispatch.maybe_dispatch(now_ms=ts(10, 2))
            self.app.dispatch.reap_results(now_ms=ts(10, 3))
            self.app.dispatch.maybe_dispatch(now_ms=ts(10, 13))
            self.assertEqual(send.call_count, 1)
        self.assertEqual(len(self.app.store.list_by_status([ThoughtStatus.AWAITING])), 1)

    def test_draft_only_one_send(self):
        report = self.app.report
        self.assertTrue(report.dispatch_report(now_ms=ts(21, 35))["fire"])
        prompt = self.fake.report_calls[0][1]
        self.assertNotIn(str(report.bank_path), prompt)
        self.assertLess(len(prompt), 2300)
        job = self.app.store.get_json("report_draft")
        result = report.reports_dir / f"draft-{job['id']}.json"
        result.write_text('{"text":"今天的回顾"}')
        self.assertEqual(report.collect_draft(ts(21, 36)), "sent")
        self.assertIsNone(report.collect_draft(ts(21, 37)))
        self.assertFalse(report.dispatch_report(now_ms=ts(21, 38))["fire"])
        self.assertEqual(self.notifier.sent, [("今天的回顾", False)])

    def test_review_does_not_use_task_budget_or_notifier(self):
        self.pulse(ts(10))
        self.assertIsNone(self.review.tick(ts(10, 2), busy=False))
        self.pulse(ts(12))
        self.assertIsNone(self.review.tick(ts(12, 2), busy=True))
        self.assertEqual(self.review.tick(ts(12, 3), busy=False), "waiting")
        job = self.app.store.get_json("video_review")
        prompt = self.review.reviewer.dispatch_review.call_args.args[1]
        self.assertNotIn("test-owner", prompt)
        self.assertLess(len(prompt), 1500)
        self.review._result(job).write_text(
            json.dumps({"bvid": self.bv, "reason": "实际展示了镜头选择"})
        )
        self.assertEqual(self.review.tick(ts(12, 4), busy=False), "sent")
        self.assertIsNone(self.review.tick(ts(14), busy=False))
        self.review.plugin.share.assert_called_once()
        self.assertFalse(self.app.store.get_json("dispatch", {}))
        self.assertFalse(self.notifier.sent)

    def test_out_of_scope_pick(self):
        self.pulse(ts(10))
        self.pulse(ts(12))
        self.review.tick(ts(12, 1), busy=False)
        self.review._result(self.app.store.get_json("video_review")).write_text(
            '{"bvid":"BV0000000000","reason":"无授权的条目"}'
        )
        self.assertEqual(self.review.tick(ts(12, 2), busy=False), "invalid")
        self.review.plugin.share.assert_not_called()

    def test_no_subtitle_no_review_no_repeat(self):
        self.pulse(ts(10))
        self.pulse(ts(12))
        self.review.plugin.prepare.return_value = []
        self.assertEqual(self.review.tick(ts(12, 2), busy=False), "empty")
        self.assertIsNone(self.review.tick(ts(14), busy=False))
        self.review.plugin.prepare.assert_called_once()
        self.review.reviewer.dispatch_review.assert_not_called()

    def test_review_expiry_and_pause(self):
        self.pulse(ts(10))
        self.pulse(ts(12))
        self.review.tick(ts(12, 1), busy=False)
        self.assertEqual(self.review.tick(ts(12, 16), busy=False), "expired")
        self.review.plugin.share.assert_not_called()
        self.app.report.dispatch_report(now_ms=ts(21, 35))
        state = self.app.store.load_control()
        state.paused = True
        self.app.store.save_control(state)
        self.assertEqual(self.app.report.collect_draft(ts(21, 36)), "cancelled")
        self.assertFalse(self.notifier.sent)

    def test_only_one_use_of_evening_intent(self):
        self.pulse(ts(20))
        self.pulse(ts(22))
        self.review.plugin.prepare.return_value = []
        self.assertEqual(self.review.tick(ts(22, 1), busy=False), "empty")
        self.assertIsNone(self.review.tick(ts(9, 1, day=13), busy=False))
        self.review.plugin.prepare.assert_called_once()

    def test_unchanged_does_not_swallow_new_activity(self):
        self.pulse(ts(10))
        with patch.object(
            self.app.ideation.conversation, "get_last_owner_active_ms", return_value=ts(10, 15)
        ):
            self.pulse(ts(10, 40))
        self.assertEqual(len(self.fake.think_calls), 2)

    def test_new_external_signal_never_counts_as_independent(self):
        from mind.application.perception_service import PerceptionBundle
        from mind.domain.models import Percept, SenseKind

        self.pulse(ts(10))
        percept = Percept("ambient-a", "bilibili", SenseKind.EXTERNAL, "标题", ts(12), ts(12))
        bundle = PerceptionBundle("", "", [percept], {})
        with patch.object(self.app.ideation.perception, "perceive", return_value=bundle):
            self.pulse(ts(12))
        self.assertIsNone(self.review.tick(ts(12, 2), busy=False))
        self.assertEqual(json.loads(self.app.ideation.interests_path.read_text()), [])
        self.review.plugin.prepare.assert_not_called()

    def test_partial_draft_can_finish_writing(self):
        service = self.app.report
        service.dispatch_report(now_ms=ts(21, 35))
        job = self.app.store.get_json("report_draft")
        path = service.reports_dir / f"draft-{job['id']}.json"
        path.write_text('{"text":"')
        self.assertIsNone(service.collect_draft(ts(21, 36)))
        path.write_text('{"text":"完成的日报"}')
        self.assertEqual(service.collect_draft(ts(21, 37)), "sent")
        self.assertEqual(len(self.notifier.sent), 1)

    def test_review_failure_cannot_lose_main_tick(self):
        import subprocess

        with patch.object(self.review, "tick", side_effect=subprocess.TimeoutExpired("fixture", 1)):
            result = self.app.coordinator.tick(now_ms=ts(1))
        self.assertEqual(result["exploration"], "failed")
        self.assertEqual(result["pulse"]["reason"], "outside_window")
