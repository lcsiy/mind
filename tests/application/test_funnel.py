"""Full Mind container operating only on isolated synthetic inputs."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mind.bootstrap import build_container
from mind.cli import main
from mind.domain.models import ThoughtStatus
from tests.fakes import FakeRuntime, ts


class TestFunnelLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"MIND_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.path = self.root / "test.toml"
        prompts = Path(__file__).resolve().parents[2] / "config/prompts"
        self.path.write_text(
            f'[mind]\nprompts_dir = "{prompts}"\n[similarity]\nuse_embeddings = false\n'
            "[filters]\nforget_prob_l1 = 0\n[dispatch]\nmax_l1_per_day = 1\n"
        )
        self.c = build_container(self.path)
        self.inbox = self.c.config.inbox_dir
        self.inbox.mkdir()
        self.task = {"level": "L1", "content": "整理测试数据并记录校验结果"}

    def ingest(self, name: str, now: int, *rows: dict):
        (self.inbox / f"{name}.json").write_text(json.dumps(list(rows)))
        return self.c.ideation.ingest_inbox(now_ms=now)

    def test_observations_and_legacy_prompt(self) -> None:
        note = {"kind": "observation", "content": self.task["content"]}
        result = self.ingest("notes", ts(10), note, {"content": "色彩变化"}, self.task)
        self.assertEqual((result["observing"], result["accepted"]), (2, 1))
        self.ingest("repeat", ts(11), note)
        observation = self.c.store.list_by_status([ThoughtStatus.OBSERVING])[0]
        self.c.approval.feedback(observation.id, "up", now_ms=ts(11))
        self.assertFalse(self.c.approval.approve(observation.id, now_ms=ts(11))["ok"])
        self.assertFalse(self.c.approval.set_level(observation.id, "L0", now_ms=ts(11))["ok"])
        self.assertFalse(self.c.dispatch.maybe_dispatch(now_ms=ts(11))["fire"])
        self.assertFalse(self.c.approval.maybe_ask(now_ms=ts(11))["fire"])
        self.assertEqual(self.ingest("empty", ts(11))["total"], 0)
        custom = self.root / "thought.md"
        custom.write_text("Custom {{ACTIVE_SUMMARY}}")
        self.c.ideation.prompt_path = custom
        runtime = FakeRuntime()
        self.c.ideation.runtime = runtime
        self.c.ideation.maybe_pulse(now_ms=ts(11), force=True)
        prompt = runtime.think_calls[0][1]
        self.assertIn("色彩变化", prompt)
        self.assertIn("observation", prompt)
        self.assertEqual(custom.read_text(), "Custom {{ACTIVE_SUMMARY}}")

    def test_exact_and_near_duplicates_share_one_independent_signal(self) -> None:
        alias = dict(self.task, content=self.task["content"] + "。")
        result = self.ingest("batch", ts(10), self.task, self.task, alias, alias)
        self.assertEqual((result["accepted"], result["duplicate"]), (1, 3))
        self.ingest("soon", ts(10, 14), alias)
        self.assertEqual(self.c.store.list_by_status([ThoughtStatus.PENDING])[0].seen_count, 1)
        self.assertFalse(self.c.dispatch.maybe_dispatch(now_ms=ts(10, 14))["fire"])
        self.ingest("later", ts(10, 15), alias, self.task)
        pending = self.c.store.list_by_status([ThoughtStatus.PENDING])
        self.assertEqual([t.seen_count for t in pending], [2])
        self.assertTrue(self.c.dispatch.maybe_dispatch(now_ms=ts(10, 15))["fire"])
        result_path = self.c.config.results_dir / f"{pending[0].id}-a1.json"
        result_path.write_text('{"outcome":"done"}')
        self.c.dispatch.reap_results(now_ms=ts(10, 16))
        self.ingest("again", ts(11), self.task, alias)
        self.assertEqual(self.c.store.find_by_prefix(pending[0].id).status, ThoughtStatus.DONE)
        self.assertFalse(self.c.store.list_by_status([ThoughtStatus.PENDING]))
        runtime = FakeRuntime()
        self.c.ideation.runtime = runtime
        self.c.ideation.maybe_pulse(now_ms=ts(11), force=True)
        self.assertIn("[已完成，避免重复] " + self.task["content"], runtime.think_calls[0][1])

    def test_different_levels_cannot_reinforce_task(self) -> None:
        self.ingest("first", ts(10), self.task)
        self.ingest("other", ts(11), dict(self.task, level="L3"), dict(self.task, level="L0"))
        self.assertEqual(self.c.store.list_by_status([ThoughtStatus.PENDING])[0].seen_count, 1)

    def test_quota_failed_dispatch_restart_and_new_day(self) -> None:
        self.ingest("batch", ts(10), self.task, {"level": "L1", "content": "统计新入库图册"})
        for t in self.c.store.list_active():
            self.c.approval.feedback(t.id, "up", now_ms=ts(10))
        fake = FakeRuntime()
        self.c.dispatch.runtime = fake
        fake.fail_next = True
        self.assertFalse(self.c.dispatch.maybe_dispatch(now_ms=ts(10))["fire"])
        self.assertTrue(self.c.dispatch.maybe_dispatch(now_ms=ts(10), dry_run=True)["fire"])
        self.assertEqual(self.c.store.get_json("dispatch"), {})
        self.assertTrue(self.c.dispatch.maybe_dispatch(now_ms=ts(10))["fire"])
        restarted = build_container(self.path)
        running = restarted.store.list_by_status([ThoughtStatus.EXECUTING])
        self.assertEqual(len(running), 1)
        self.assertEqual((running[0].attempts, running[0].lease_until), (1, ts(10, 30)))
        self.assertEqual(restarted.dispatch.maybe_dispatch(now_ms=ts(11))["reason"], "l1_budget")
        self.assertEqual(restarted.store.get_json("dispatch")["l1_count"], 1)
        self.assertEqual(restarted.store.load_dispatch("2026-12-13", 0, ts(10, day=13)).l1_count, 0)
        restarted.store.set_json("dispatch", {"day": "2026-12-12", "task_count": 1})
        self.assertEqual(restarted.dispatch.maybe_dispatch(now_ms=ts(11))["reason"], "l1_budget")

    def test_local_transaction_rollback(self) -> None:
        self.ingest("one", ts(10), self.task)
        t = self.c.store.list_active()[0]
        self.c.approval.feedback(t.id, "up", now_ms=ts(10))
        with sqlite3.connect(self.c.config.db_path) as conn:
            conn.execute("""CREATE TRIGGER fail_state BEFORE INSERT ON kv_state
                WHEN NEW.key = 'dispatch' BEGIN SELECT RAISE(ABORT, 'quota'); END""")
        conn.close()
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.dispatch.maybe_dispatch(now_ms=ts(11))
        self.assertEqual(self.c.store.find_by_prefix(t.id).attempts, 0)
        self.assertEqual(self.c.store.get_json("dispatch"), {})

    def test_replayed_file_is_not_a_second_signal(self) -> None:
        with sqlite3.connect(self.c.config.db_path) as conn:
            conn.execute("""CREATE TRIGGER fail_marker BEFORE INSERT ON kv_state
                WHEN NEW.key = 'processed_inbox' BEGIN SELECT RAISE(ABORT, 'marker'); END""")
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.IntegrityError):
            self.ingest("original", ts(10), self.task)
        self.assertEqual(self.c.store.list_active(), [])
        self.assertTrue((self.inbox / "original.json").is_file())
        with conn:
            conn.execute("DROP TRIGGER fail_marker")
        with patch("mind.application.ideation_service.shutil.move", side_effect=OSError):
            self.c.ideation.ingest_inbox(now_ms=ts(11))
        self.c.ideation.ingest_inbox(now_ms=ts(12))
        self.assertEqual(self.c.store.list_active()[0].seen_count, 1)
        self.assertFalse(self.c.dispatch.maybe_dispatch(now_ms=ts(12))["fire"])

    def test_recent_file_retained_when_marker_history_is_full(self) -> None:
        self.c.store.set_json("processed_inbox", {"files": [f"{i}.json" for i in range(200)]})
        self.ingest("recent", ts(10), self.task)
        self.ingest("empty", ts(11))
        replay = self.ingest("recent", ts(12), self.task)
        self.assertEqual(replay["total"], 0)
        self.assertEqual(self.c.store.list_active()[0].seen_count, 1)
        self.assertEqual(self.c.store.get_json("processed_inbox")["intake"]["total"], 1)

    def test_explain_and_expire(self) -> None:
        self.ingest("notes", ts(10), self.task, {"content": "只记下想法"})
        preview = self.c.dispatch.maybe_dispatch(now_ms=ts(10), dry_run=True)
        self.assertEqual(preview["reason"], "l1_low_value")
        self.assertEqual(preview["funnel"]["held"], 1)
        ledger = self.c.report.generate_ledger(now_ms=ts(10))
        summary = Path(ledger["path"]).read_text()
        self.assertIn("观察 1", summary)
        self.assertIn("自主预算 0/1", summary)
        out = io.StringIO()
        with (
            patch("mind.infrastructure.clock.SystemClock.now_ms", return_value=ts(10)),
            redirect_stdout(out),
        ):
            self.assertEqual(main(["--config", str(self.path), "status"]), 0)
        self.assertEqual(json.loads(out.getvalue())["funnel"], preview["funnel"])
        self.assertEqual(self.c.dispatch.reap_results(now_ms=ts(22))["expired_ttl"], 2)
        self.assertEqual(self.c.maintenance.compact(now_ms=ts(22))["archived"], 2)

    def test_custom_idle_time_binds_both_selection_and_expiry(self) -> None:
        self.path.write_text(
            self.path.read_text().replace("[filters]", "[filters]\nl1_idle_hours=1")
        )
        self.c = build_container(self.path)
        self.ingest("test", ts(10), self.task, {"content": "观察"})
        self.assertEqual(self.c.dispatch.reap_results(now_ms=ts(10, 59))["expired_ttl"], 0)
        self.assertEqual(self.c.dispatch.maybe_dispatch(now_ms=ts(11))["reason"], "l1_stale")
        self.assertEqual(self.c.dispatch.reap_results(now_ms=ts(11))["expired_ttl"], 2)

    def test_no_resurrection_by_late_results(self) -> None:
        self.ingest("msg", ts(10), {"level": "L0", "content": "早安"})
        first = self.c.dispatch.maybe_dispatch(now_ms=ts(10))
        self.c.dispatch.reap_results(now_ms=ts(11))
        tid = first["thought_id"]
        (self.c.config.results_dir / f"{tid}-a1.json").write_text('{"outcome":"done"}')
        self.assertEqual(self.c.dispatch.reap_results(now_ms=ts(11, 1))["completed"], 0)
        self.assertEqual(self.c.store.find_by_prefix(tid).status, ThoughtStatus.DROPPED)

    def test_day_replay_with_thirty_synthetic_inputs(self) -> None:
        """The first 6 L1s recur. Disable chance forgetting to isolate the gates."""
        import hashlib
        from collections import Counter

        self.path.write_text(
            self.path.read_text().replace("max_l1_per_day = 1", "max_l1_per_day = 4")
        )
        c = build_container(self.path)
        fake = FakeRuntime()
        c.dispatch.runtime = fake
        c.ideation.runtime = fake
        c.report.runtime = fake
        c.approval.runtime = fake
        c.maintenance.runtime = fake

        def row(level: str, n: int) -> dict:
            content = hashlib.sha256(f"synthetic-{level}-{n}".encode()).hexdigest()[:24]
            return {"level": level, "content": content}

        # 15 distinct L1s, 6 recurrences and 9 L0s, all inside the configured window.
        pulses = [[row("L1", i)] for i in range(15)] + [[] for _ in range(3)]
        for i in range(6):
            pulses[12 + i].append(row("L1", i))
        for i in range(9):
            pulses[2 * i].append(row("L0", i))
        totals: Counter[str] = Counter()
        for minute in range(14 * 60 + 30):
            now = ts(9) + minute * 60_000
            if minute % 35 == 0 and minute // 35 < len(pulses):
                (self.inbox / f"pulse-{minute}.json").write_text(json.dumps(pulses[minute // 35]))
            result = c.coordinator.tick(now_ms=now)
            for key in ("total", "duplicate"):
                totals[key] += result["ingest"].get(key, 0)
            dispatch = result["dispatch"]
            if dispatch["fire"]:
                totals[dispatch["level"]] += 1
                path = c.config.results_dir / f"{dispatch['thought_id']}-a1.json"
                path.write_text('{"outcome":"done"}')
        self.assertEqual(totals, {"total": 30, "duplicate": 6, "L0": 9, "L1": 4})
        self.assertEqual(len(fake.exec_calls), 13)
        self.assertEqual(len(c.store.list_by_status([ThoughtStatus.DONE])), 13)
        self.assertEqual(c.store.get_json("dispatch")["l1_count"], 4)
        report = c.report.generate_ledger(now_ms=ts(23, 29))
        self.assertEqual(report["intake"]["total"], 30)
        self.assertEqual(report["intake"]["duplicate"], 6)
        self.assertEqual(c.report.generate_ledger(now_ms=ts(9, day=13))["intake"]["total"], 0)
