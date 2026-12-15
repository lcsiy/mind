"""Application services and TickCoordinator integration tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mind.application.approval_service import ApprovalService
from mind.application.dispatch_service import DispatchService
from mind.application.ideation_service import IdeationService
from mind.application.maintenance_service import MaintenanceService
from mind.application.perception_service import PerceptionService
from mind.application.report_service import ReportService
from mind.application.sense_registry import SenseRegistry
from mind.application.tick_coordinator import TickCoordinator
from mind.domain.events import EventBus
from mind.domain.models import PromptIdentity, SenseKind, ThoughtStatus
from mind.domain.policies.dispatch import DispatchConfig, DispatchPolicy
from mind.domain.policies.filters import (
    ApprovalGateFilter,
    FilterPipeline,
    ForgettingFilter,
    RedlineFilter,
    ResonanceFilter,
    DEFAULT_TTL_HOURS,
)
from mind.domain.policies.rhythm import RhythmConfig, RhythmPolicy
from mind.domain.policies.scoring import DefaultScoringStrategy
from mind.domain.policies.time_window import TimeWindow
from mind.infrastructure.persistence.markdown_bank import MarkdownBankProjector
from mind.infrastructure.persistence.sqlite_store import SqlitePerceptAdapter, SqliteStore
from tests.fakes import (
    FakeClock,
    FakeConversationSource,
    FakeRuntime,
    FakeSense,
    FakeSimilarity,
    ts,
)


class TestLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.prompts = root / "prompts"
        self.prompts.mkdir(parents=True)
        for name in ("think.md", "execute.md", "ask.md", "report.md"):
            (self.prompts / name).write_text(
                f"PROMPT {name} {{{{OWNER_NAME}}}} {{{{AGENT_NAME}}}} {{{{CHANNEL}}}} {{{{OWNER_ID}}}} "
                f"{{{{RUN_ID}}}} {{{{INBOX_PATH}}}} {{{{ID}}}} {{{{CONTENT}}}} {{{{ITEMS}}}} {{{{LEDGER_PATH}}}} {{{{RECENT_CHAT}}}} {{{{PERCEPTS}}}}",
                encoding="utf-8",
            )
        self.inbox_dir = root / "data/inbox"
        self.results_dir = root / "data/results"
        self.reports_dir = root / "data/reports"
        self.bank_path = root / "workspace/thought-bank.md"
        self.archive_dir = root / "workspace"

        self.clock = FakeClock(ts(10, 0, day=12))
        self.store = SqliteStore(root / "data/mind.db")
        self.percept_repo = SqlitePerceptAdapter(self.store)
        self.events = EventBus()
        self.runtime = FakeRuntime()
        self.conversation = FakeConversationSource(last_active_ms=0, transcript="Owner: Good morning")
        self.identity = PromptIdentity(
            owner_name="Alice",
            agent_name="Atlas",
            owner_id="owner_01",
            channel="webhook",
        )
        self.projector = MarkdownBankProjector(self.bank_path, self.archive_dir)
        self.registry = SenseRegistry()
        self.registry.register(FakeSense("recent_chat", SenseKind.INTERNAL, "Alice: 早安"))
        self.registry.register(FakeSense("bilibili", SenseKind.EXTERNAL, "B站刷到「DeepSeek」", cooldown_min=90))
        self.registry.register(FakeSense("broken", SenseKind.EXTERNAL, raise_err="timeout"))

        self.perception = PerceptionService(
            clock=self.clock,
            registry=self.registry,
            percepts=self.percept_repo,
            states=self.store,
            events=self.events,
            conversation=self.conversation,
            external_sample_prob=1.0,
            max_external_per_pulse=2,
        )
        rhythm_pol = RhythmPolicy(RhythmConfig(trigger_prob=1.0))
        filter_pipe = FilterPipeline([
            RedlineFilter(),
            ApprovalGateFilter(),
            ResonanceFilter(FakeSimilarity(), threshold=0.88, repo=self.store),
            ForgettingFilter(forget_prob_l1=0.0),
        ])
        scoring = DefaultScoringStrategy(DEFAULT_TTL_HOURS)
        dispatch_pol = DispatchPolicy(DispatchConfig(), scoring=scoring)

        self.ideation = IdeationService(
            clock=self.clock,
            thoughts=self.store,
            percepts=self.percept_repo,
            states=self.store,
            runtime=self.runtime,
            projector=self.projector,
            perception=self.perception,
            conversation=self.conversation,
            rhythm_policy=rhythm_pol,
            filter_pipeline=filter_pipe,
            events=self.events,
            prompt_path=self.prompts / "think.md",
            inbox_dir=self.inbox_dir,
            ttl_hours=DEFAULT_TTL_HOURS,
            identity=self.identity,
            bank_path=self.bank_path,
            mind_bin=root / "bin/mind",
        )
        self.dispatch = DispatchService(
            clock=self.clock,
            thoughts=self.store,
            states=self.store,
            runtime=self.runtime,
            projector=self.projector,
            conversation=self.conversation,
            dispatch_policy=dispatch_pol,
            events=self.events,
            prompt_path=self.prompts / "execute.md",
            results_dir=self.results_dir,
            mind_bin=root / "bin/mind",
            identity=self.identity,
            bank_path=self.bank_path,
            record_execution_fn=self.store.record_execution,
        )
        self.approval = ApprovalService(
            clock=self.clock,
            thoughts=self.store,
            states=self.store,
            runtime=self.runtime,
            projector=self.projector,
            events=self.events,
            prompt_path=self.prompts / "ask.md",
            mind_bin=root / "bin/mind",
            ttl_hours=DEFAULT_TTL_HOURS,
            exec_window=TimeWindow("09:00", "23:30"),
            identity=self.identity,
            bank_path=self.bank_path,
        )
        self.maintenance = MaintenanceService(
            clock=self.clock,
            thoughts=self.store,
            runtime=self.runtime,
            projector=self.projector,
            scoring=scoring,
            events=self.events,
        )
        self.report = ReportService(
            dispatch_policy=dispatch_pol,
            clock=self.clock,
            thoughts=self.store,
            percepts=self.percept_repo,
            states=self.store,
            runtime=self.runtime,
            events=self.events,
            prompt_path=self.prompts / "report.md",
            reports_dir=self.reports_dir,
            bank_path=self.bank_path,
            mind_bin=root / "bin/mind",
            identity=self.identity,
        )
        self.coord = TickCoordinator(
            clock=self.clock,
            states=self.store,
            ideation=self.ideation,
            dispatch=self.dispatch,
            approval=self.approval,
            maintenance=self.maintenance,
            report=self.report,
            lock_path=root / "data/tick.lock",
            pulse_window=TimeWindow("09:00", "23:00"),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_end_to_end_pulse_ingest_dispatch_reap_ask_compact(self) -> None:
        # 1. Tick at 10:00 AM fires pulse + perceives world, and must NOT run 03:xx cleanup mid-day
        t1 = self.coord.tick()
        self.assertTrue(t1["pulse"]["fire"])
        self.assertNotIn("cleanup", t1["schedules"])
        self.assertNotIn("compact", t1["schedules"])
        self.assertEqual(len(self.runtime.think_calls), 1)
        run_id = t1["pulse"]["run_id"]
        recent_ext = self.store.list_recent_percepts(self.clock.now_ms(), limit=10)
        self.assertTrue(any(p.sense == "bilibili" for p in recent_ext))

        # 2. Think turn writes inbox JSON (fenced markdown JSON, L0 + L1 + L2 + L3)
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "run_id": run_id,
            "thoughts": [
                {"level": "L0", "content": "早安呀，刚刚刷到一条有意思的视频", "source": "世界感知", "percept_ids": [recent_ext[0].id]},
                {"level": "L1", "content": "整理十二月编年草稿", "source": "记忆"},
                {"level": "L2", "content": "要不要把 B 站检索词加一个新方向", "source": "世界感知"},
                {"level": "L3", "content": "删除全部历史归档", "source": "测试"},
            ],
        }
        (self.inbox_dir / f"{run_id}.json").write_text(
            "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```",
            encoding="utf-8",
        )

        # 3. Next tick ingests inbox, dispatches L0, and asks for L2
        self.clock.advance(60_000)
        t2 = self.coord.tick()
        self.assertEqual(t2["ingest"]["accepted"], 2)  # L0 + L1
        self.assertEqual(t2["ingest"]["awaiting"], 1)  # L2
        self.assertEqual(t2["ingest"]["dropped"], 1)   # L3
        self.assertTrue(t2["dispatch"]["fire"])
        self.assertEqual(t2["dispatch"]["level"], "L0")
        self.assertTrue(t2["ask"]["fire"])
        self.assertTrue(self.bank_path.is_file())
        self.assertIn("整理十二月编年草稿", self.bank_path.read_text(encoding="utf-8"))

        # 4. Explicit interest qualifies the L1 when the L0 result is reaped.
        task = self.store.list_by_status([ThoughtStatus.PENDING])[0]
        self.assertFalse(self.dispatch.maybe_dispatch()["fire"])
        self.approval.feedback(task.id, "up")
        l0_id = t2["dispatch"]["thought_id"]
        self.results_dir.mkdir(parents=True, exist_ok=True)
        (self.results_dir / f"{l0_id}.json").write_text(
            json.dumps({"outcome": "done", "summary": "sent", "message_id": "om_123"}),
            encoding="utf-8",
        )
        self.clock.advance(60_000)
        t3 = self.coord.tick()
        self.assertEqual(t3["reap"]["completed"], 1)
        self.assertEqual(self.store.find_by_prefix(l0_id).status, ThoughtStatus.DONE)
        self.assertTrue(t3["dispatch"]["fire"])
        self.assertEqual(t3["dispatch"]["level"], "L1")

        # 5. Approve L2 and verify it moves to PENDING
        l2_id = t2["ask"]["ids"][0]
        app = self.approval.approve(l2_id, now_ms=self.clock.now_ms())
        self.assertTrue(app["ok"])
        self.assertEqual(self.store.find_by_prefix(l2_id).status, ThoughtStatus.PENDING)

        # 6. Compact archives resolved thoughts (L0 DONE + L3 DROPPED)
        comp = self.maintenance.compact(now_ms=self.clock.now_ms())
        self.assertEqual(comp["archived"], 2)
        self.assertTrue(Path(comp["archive"]).is_file())

    def test_failed_twice_drops_and_lease_expires(self) -> None:
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        (self.inbox_dir / "r1.json").write_text(
            json.dumps({"thoughts": [{"level": "L1", "content": "跑一次脚本", "source": "test"}]}),
            encoding="utf-8",
        )
        self.ideation.ingest_inbox(now_ms=self.clock.now_ms())
        self.approval.feedback(self.store.list_active()[0].id, "up")
        d1 = self.dispatch.maybe_dispatch(now_ms=self.clock.now_ms())
        tid = d1["thought_id"]

        # Lease expires after 35 minutes -> back to PENDING
        self.clock.advance(35 * 60_000)
        r1 = self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(r1["expired_leases"], 1)
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.PENDING)

        # Second attempt fails via attempt-scoped result file -> DROPPED
        self.clock.advance(20 * 60_000)
        d2 = self.dispatch.maybe_dispatch(now_ms=self.clock.now_ms())
        self.assertTrue(d2["fire"])
        self.results_dir.mkdir(parents=True, exist_ok=True)
        (self.results_dir / f"{tid}-a2.json").write_text(
            json.dumps({"outcome": "failed", "summary": "err"}), encoding="utf-8"
        )
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.DROPPED)

    def test_attempt1_result_does_not_drop_attempt2_and_malformed_results_ignored(self) -> None:
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        (self.inbox_dir / "r1.json").write_text(
            json.dumps({"thoughts": [{"level": "L1", "content": "跑一次脚本", "source": "test"}]}),
            encoding="utf-8",
        )
        self.ideation.ingest_inbox(now_ms=self.clock.now_ms())
        self.approval.feedback(self.store.list_active()[0].id, "up")
        d1 = self.dispatch.maybe_dispatch(now_ms=self.clock.now_ms())
        tid = d1["thought_id"]

        # Attempt 1 fails -> back to PENDING
        self.results_dir.mkdir(parents=True, exist_ok=True)
        (self.results_dir / f"{tid}-a1.json").write_text(
            json.dumps({"outcome": "failed", "summary": "err1"}), encoding="utf-8"
        )
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.PENDING)

        # Attempt 2 starts; reaping before a2 exists must NOT consume a1 again
        self.clock.advance(50 * 60_000)
        d2 = self.dispatch.maybe_dispatch(now_ms=self.clock.now_ms())
        self.assertTrue(d2["fire"])
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.EXECUTING)

        # Invalid UTF-8 or non-list artifacts in a2 must be ignored gracefully
        (self.results_dir / f"{tid}-a2.json").write_bytes(b"\xff\xfe\xfd")
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.EXECUTING)

        (self.results_dir / f"{tid}-a2.json").write_text(
            json.dumps({"outcome": "done", "artifacts": "not-a-list"}), encoding="utf-8"
        )
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.EXECUTING)

        (self.results_dir / f"{tid}-a2.json").write_text(
            json.dumps({"outcome": "done", "artifacts": ["ok.md"]}), encoding="utf-8"
        )
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(tid).status, ThoughtStatus.DONE)

    def test_l0_lease_expiry_never_retries_and_inbox_quarantine_and_per_file_events(self) -> None:
        from mind.domain.events import DomainEvent, ThoughtIngested

        ingested_events: list[ThoughtIngested] = []
        def record(event: DomainEvent) -> None:
            if isinstance(event, ThoughtIngested):
                ingested_events.append(event)

        self.events.subscribe(ThoughtIngested, record)

        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        # Malformed shapes must be quarantined without blocking later valid files
        (self.inbox_dir / "01_bad_list.json").write_text(
            json.dumps({"thoughts": 1}), encoding="utf-8"
        )
        (self.inbox_dir / "02_bad_pids.json").write_text(
            json.dumps({"thoughts": [{"level": "L1", "content": "x", "percept_ids": 1}]}),
            encoding="utf-8",
        )
        (self.inbox_dir / "03_dup_in_same_file.json").write_text(
            json.dumps({
                "thoughts": [
                    {"level": "L0", "content": "只发一次的消息", "source": "对话"},
                    {"level": "L0", "content": "只发一次的消息", "source": "对话"},
                ]
            }),
            encoding="utf-8",
        )
        (self.inbox_dir / "04_second.json").write_text(
            json.dumps({"thoughts": [{"level": "L1", "content": "独立小事", "source": "判断"}]}),
            encoding="utf-8",
        )

        res = self.ideation.ingest_inbox(now_ms=self.clock.now_ms())
        self.assertEqual(res["files_failed"], 2)
        self.assertEqual(res["files"], 2)
        self.assertEqual(res["accepted"], 2)
        self.assertEqual(res["duplicate"], 1)
        self.assertEqual(len(ingested_events), 2)
        self.assertEqual((ingested_events[0].accepted, ingested_events[0].duplicate), (1, 1))
        self.assertEqual((ingested_events[1].accepted, ingested_events[1].duplicate), (1, 0))

        # Dispatch L0 and let lease expire -> must drop, never retry
        d = self.dispatch.maybe_dispatch(now_ms=self.clock.now_ms())
        self.assertEqual(d["level"], "L0")
        l0_id = d["thought_id"]
        self.assertEqual(self.store.find_by_prefix(l0_id).seen_count, 2)
        self.clock.advance(35 * 60_000)
        self.dispatch.reap_results(now_ms=self.clock.now_ms())
        self.assertEqual(self.store.find_by_prefix(l0_id).status, ThoughtStatus.DROPPED)

    def test_tick_isolates_scheduled_failure(self) -> None:
        from unittest import mock

        self.clock = FakeClock(ts(21, 36, day=12))
        self.coord.clock = self.clock
        self.report.clock = self.clock
        with mock.patch.object(
            self.report, "dispatch_report", side_effect=OSError("unreadable prompt")
        ):
            res = self.coord.tick(now_ms=self.clock.now_ms())
        self.assertTrue(res["ok"])
        self.assertIn("ledger", res["schedules"])
        self.assertFalse(res["schedules"]["report"]["ok"])
        self.assertIn("unreadable prompt", res["schedules"]["report"]["error"])
        self.assertIn("reap", res)

    def test_paused_blocks_ask_and_report_and_daily_schedules_run_once(self) -> None:
        # Advance to 21:36 on day 12 -> ledger + report should run once
        self.clock = FakeClock(ts(21, 36, day=12))
        self.coord.clock = self.clock
        self.report.clock = self.clock
        res1 = self.coord.tick(now_ms=self.clock.now_ms())
        self.assertIn("ledger", res1["schedules"])
        self.assertIn("report", res1["schedules"])
        self.assertEqual(len(self.runtime.report_calls), 1)

        # Second tick same day does not duplicate ledger/report
        res2 = self.coord.tick(now_ms=self.clock.now_ms() + 60_000)
        self.assertNotIn("ledger", res2["schedules"])
        self.assertNotIn("report", res2["schedules"])

    def test_identity_prompt_placeholders_and_cleanup_delegation(self) -> None:
        self.ideation.maybe_pulse(now_ms=self.clock.now_ms(), force=True)
        _, prompt, _ = self.runtime.think_calls[0]
        self.assertIn("Alice Atlas webhook owner_01", prompt)

        res = self.maintenance.cleanup(now_ms=self.clock.now_ms())
        self.assertTrue(res["ok"])
        self.assertEqual(len(self.runtime.cleanup_calls), 1)
        self.assertEqual(len(res["removed"]), 1)

    def test_failed_cleanup_retains_retry_eligibility(self) -> None:
        from unittest import mock

        self.clock = FakeClock(ts(3, 12, day=12))
        self.coord.clock = self.clock
        self.maintenance.clock = self.clock

        with mock.patch.object(
            self.runtime,
            "maintenance_cleanup",
            return_value={"ok": False, "error": "timeout", "removed": []},
        ):
            r1 = self.coord.tick(now_ms=self.clock.now_ms())
        self.assertFalse(r1["schedules"]["cleanup"]["ok"])

        # Subsequent tick in the same cleanup window must retry because last_cleanup_day was not marked
        self.clock.advance(60_000)
        r2 = self.coord.tick(now_ms=self.clock.now_ms())
        self.assertTrue(r2["schedules"]["cleanup"]["ok"])
        self.assertEqual(self.store.get_json("schedule_runs", {}).get("last_cleanup_day"), "2026-12-12")
