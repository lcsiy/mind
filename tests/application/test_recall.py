"""Exercise forgotten L1s through real SQLite transactions, with no host calls."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mind.bootstrap import build_container
from mind.domain.models import ThoughtStatus
from mind.infrastructure.adapters.noop import NoopAgentRuntime
from tests.fakes import ts


class TestRecall(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"MIND_HOME": temp.name})
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(temp.name) / "mind.toml"
        prompts = Path(__file__).resolve().parents[2] / "config/prompts"
        self.path.write_text(
            f'[mind]\nprompts_dir="{prompts}"\n[filters]\nforget_prob_l1=1.0\n'
            "[similarity]\nuse_embeddings=false\n[dispatch]\nmax_l1_per_day=1\n"
        )
        self.c = build_container(self.path)
        self.assertIsInstance(self.c.dispatch.runtime, NoopAgentRuntime)
        self.inbox = self.c.config.inbox_dir
        self.inbox.mkdir()
        self.title = "核查 report.csv 的索引并整理缺失的部分"

    def ingest(self, name: str, now: int, *items: str) -> dict:
        payload = [{"level": "L1", "content": text} for text in items]
        (self.inbox / f"{name}.json").write_text(json.dumps(payload))
        return self.c.ideation.ingest_inbox(now_ms=now)

    def test_sleep_alias_restart_wake_once_and_dispatch(self) -> None:
        alias = self.title + "。"
        batch = self.ingest("first", ts(10), self.title, alias, self.title)
        self.assertEqual((batch["forgotten"], batch["duplicate"], batch["awakened"]), (1, 2, 0))
        t = self.c.store.list_by_status([ThoughtStatus.DORMANT])[0]
        self.assertNotIn(self.title, self.c.ideation._active_summary())
        self.assertEqual(self.c.maintenance.compact(now_ms=ts(10))["archived"], 1)
        self.assertFalse(self.c.approval.approve(t.id, now_ms=ts(10))["ok"])
        self.assertFalse(self.c.approval.set_level(t.id, "L1", now_ms=ts(10))["ok"])
        self.assertEqual(self.ingest("soon", ts(10, 14), alias)["awakened"], 0)
        self.c = build_container(self.path)
        self.assertEqual(self.ingest("next", ts(10, 15), alias, self.title)["awakened"], 1)
        woke = self.c.store.find_by_prefix(t.id)
        self.assertEqual(
            (woke.status, woke.seen_count, woke.content), (ThoughtStatus.PENDING, 2, self.title)
        )
        self.assertEqual(woke.expires_at, t.expires_at)
        self.assertEqual(self.ingest("next", ts(11), alias)["total"], 0)
        self.assertEqual(self.c.dispatch.maybe_dispatch(now_ms=ts(11))["thought_id"], t.id)
        ledger = self.c.report.generate_ledger(now_ms=ts(11))
        self.assertEqual(ledger["intake"]["awakened"], 1)
        self.assertEqual(ledger["intake"]["forgotten"], 1)
        self.assertEqual(ledger["funnel"]["dormant"], 0)

    def test_rewording_with_new_id_and_quota(self) -> None:
        self.ingest("first", ts(10), self.title)
        result = self.ingest("next", ts(10, 16), self.title + "。")
        self.assertEqual((result["awakened"], result["duplicate"]), (1, 1))
        self.c.store.set_json("dispatch", {"day": "2026-12-12", "l1_count": 1})
        self.assertEqual(self.c.dispatch.maybe_dispatch(now_ms=ts(11))["reason"], "l1_budget")

    def test_rejected_alias_cannot_wake_original(self) -> None:
        alias = self.title + "。"
        self.ingest("first", ts(10), self.title, alias)
        dup = self.c.store.list_by_status([ThoughtStatus.DUPLICATE])[0]
        self.c.approval.feedback(dup.id, "down", now_ms=ts(10, 5))
        self.assertEqual(self.ingest("second", ts(11), alias)["awakened"], 0)
        self.c.approval.feedback(dup.id, "up", now_ms=ts(11, 5))
        self.c.approval.drop(dup.id, "skip", now_ms=ts(11, 6))
        self.assertEqual(self.ingest("third", ts(12), alias)["awakened"], 0)
        self.assertEqual(self.ingest("original", ts(13), self.title)["awakened"], 1)

    def test_conflicting_legacy_alias_is_ignored(self) -> None:
        self.ingest("first", ts(10), "上午核查日志", "下午核查日志")
        first, second = self.c.store.list_active()
        second.status = ThoughtStatus.DUPLICATE
        second.canonical_id = first.id
        self.c.store.upsert(second)
        self.assertEqual(self.ingest("later", ts(11), second.content)["awakened"], 0)

    def test_no_revival_from_terminal_or_negative_feedback(self) -> None:
        self.ingest("first", ts(10), self.title)
        t = self.c.store.list_active()[0]
        self.c.approval.feedback(t.id, "down", now_ms=ts(10, 5))
        self.assertEqual(self.ingest("next", ts(11), self.title, self.title + "。")["awakened"], 0)
        self.c.approval.drop(t.id, "一闪而过", now_ms=ts(11))
        self.assertEqual(self.ingest("again", ts(12), self.title)["awakened"], 0)
        self.assertEqual(self.c.store.find_by_prefix(t.id).status, ThoughtStatus.DROPPED)

    def test_idle_boundary_even_with_feedback_and_without_reap(self) -> None:
        self.ingest("first", ts(10), self.title)
        t = self.c.store.list_active()[0]
        self.c.approval.feedback(t.id, "up", now_ms=ts(21))
        self.assertFalse(self.c.dispatch.maybe_dispatch(now_ms=ts(21))["fire"])
        self.assertEqual(self.ingest("after", ts(22), self.title)["awakened"], 0)
        self.assertEqual(self.c.dispatch.reap_results(now_ms=ts(22))["expired_ttl"], 1)
        self.assertEqual(self.c.maintenance.compact(now_ms=ts(22))["archived"], 1)

    def test_hard_ttl_and_manual_end(self) -> None:
        self.ingest("first", ts(10), self.title)
        t = self.c.store.list_active()[0]
        t.expires_at = ts(10, 20)
        self.c.store.upsert(t)
        self.assertEqual(self.ingest("expired", ts(10, 21), self.title)["awakened"], 0)
        self.c.dispatch.reap_results(now_ms=ts(11))
        self.assertEqual(self.c.store.find_by_prefix(t.id).status, ThoughtStatus.EXPIRED)

    def test_conflicting_windows_and_cross_midnight(self) -> None:
        self.ingest("morning", ts(20), "核查上午的记录并写入 notes.md")
        self.ingest("afternoon", ts(21), "核查下午的记录并写入 notes.md")
        self.assertEqual(len(self.c.store.list_by_status([ThoughtStatus.DORMANT])), 2)
        self.ingest("night", ts(23), self.title)
        self.assertEqual(self.ingest("tomorrow", ts(0, day=13), self.title)["awakened"], 1)
        self.assertEqual(len(self.c.store.list_by_status([ThoughtStatus.PENDING])), 1)
