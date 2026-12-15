"""Domain filter pipeline, rhythm, scoring, and dispatch policy tests."""
from __future__ import annotations

import random
import unittest

from mind.domain.models import ControlState, DispatchState, Level, RhythmState, Thought, ThoughtStatus
from mind.domain.policies.dispatch import DispatchConfig, DispatchPolicy
from mind.domain.policies.filters import (
    ApprovalGateFilter,
    ExpiryConfig,
    FilterPipeline,
    ForgettingFilter,
    RedlineFilter,
    ResonanceFilter,
    evaluate_expiry,
)
from mind.domain.policies.rhythm import RhythmConfig, RhythmPolicy
from mind.domain.policies.scoring import DefaultScoringStrategy
from tests.fakes import FakeSimilarity, ts


def _make_thought(
    tid: str,
    level: Level = Level.L1,
    content: str = "整理笔记",
    status: ThoughtStatus = ThoughtStatus.PENDING,
    created_at: int = 0,
    expires_at: int = 9_999_999_999_999,
) -> Thought:
    return Thought(
        id=tid,
        date="2026-12-12",
        level=level,
        content=content,
        source="test",
        status=status,
        created_at=created_at or ts(10, 0),
        updated_at=created_at or ts(10, 0),
        last_seen_at=created_at or ts(10, 0),
        expires_at=expires_at,
    )


class TestFiltersAndPolicies(unittest.TestCase):
    def test_redline_and_approval_gate(self) -> None:
        pipe = FilterPipeline([
            RedlineFilter(),
            ApprovalGateFilter(),
            ForgettingFilter(forget_prob_l1=0.0),
        ])
        now = ts(11, 0)
        l3 = _make_thought("l3_1", Level.L3, "删掉配置")
        d3, _ = pipe.apply(l3, [], now)
        self.assertIsNotNone(d3)
        self.assertEqual(l3.status, ThoughtStatus.DROPPED)

        l2 = _make_thought("l2_1", Level.L2, "修改 OpenClaw 配置")
        d2, _ = pipe.apply(l2, [], now)
        self.assertIsNotNone(d2)
        self.assertEqual(l2.status, ThoughtStatus.AWAITING)

    def test_l0_never_forgotten_while_l1_can_forget(self) -> None:
        flt = ForgettingFilter(forget_prob_l1=1.0)
        l0 = _make_thought("id0", Level.L0, "早安")
        l1 = _make_thought("id1", Level.L1, "翻日志")
        self.assertIsNone(flt.evaluate(l0, [], ts(11)))
        dec = flt.evaluate(l1, [], ts(11))
        assert dec is not None
        self.assertEqual(dec.target_status, ThoughtStatus.DORMANT)

    def test_resonance_against_recent_done_and_pending(self) -> None:
        now = ts(12, 0)
        done_canon = _make_thought(
            "canon1",
            Level.L1,
            "整理十二月编年草稿第三章进度",
            status=ThoughtStatus.DONE,
            created_at=ts(10, 0),
        )
        new_dup = _make_thought(
            "dup1",
            Level.L1,
            "整理十二月编年草稿第三章进度。",
            created_at=now,
        )
        pipe = FilterPipeline([ResonanceFilter(FakeSimilarity(), threshold=0.88)])
        dec, touched = pipe.apply(new_dup, [done_canon], now)
        self.assertIsNotNone(dec)
        self.assertEqual(new_dup.status, ThoughtStatus.DUPLICATE)
        self.assertEqual(new_dup.canonical_id, "canon1")
        self.assertIsNotNone(touched)
        self.assertEqual(done_canon.seen_count, 2)

    def test_expiry_l0_freshness_and_ttl(self) -> None:
        now = ts(12, 0)
        stale_l0 = _make_thought("l0_old", Level.L0, "早安", created_at=now - 20 * 60_000)
        fresh_l0 = _make_thought("l0_new", Level.L0, "午安", created_at=now - 5 * 60_000)
        ttl_l1 = _make_thought("l1_exp", Level.L1, "旧任务", created_at=now - 100_000, expires_at=now - 1)
        changed = evaluate_expiry([stale_l0, fresh_l0, ttl_l1], now, ExpiryConfig(l0_max_age_min=15))
        self.assertEqual({t.id for t in changed}, {"l0_old", "l1_exp"})
        self.assertEqual(stale_l0.status, ThoughtStatus.EXPIRED)
        self.assertEqual(fresh_l0.status, ThoughtStatus.PENDING)

    def test_rhythm_policy_gates(self) -> None:
        rng = random.Random(42)
        pol = RhythmPolicy(RhythmConfig(trigger_prob=1.0, gap_min=30, gap_jitter_min=0), rng=rng)
        now = ts(14, 0)
        ctrl = ControlState(paused=False)
        rhythm = RhythmState(day="2026-12-12")

        self.assertEqual(pol.evaluate(ts(23, 30), ctrl, rhythm, 0).reason, "outside_window")
        self.assertEqual(
            pol.evaluate(now, ControlState(paused=True), rhythm, 0).reason, "paused"
        )
        self.assertEqual(
            pol.evaluate(now, ctrl, rhythm, now - 5 * 60_000).reason, "cooldown"
        )
        dec = pol.evaluate(now, ctrl, rhythm, 0)
        self.assertTrue(dec.fire)
        self.assertEqual(dec.next_pulse_at, now + 30 * 60_000)

    def test_dispatch_l0_fast_track_and_task_gap(self) -> None:
        now = ts(14, 0)
        pol = DispatchPolicy(DispatchConfig(), DefaultScoringStrategy())
        ctrl = ControlState(paused=False)
        dsp = DispatchState(
            day="2026-12-12",
            last_task_at=now - 10 * 60_000,  # within 45min task gap
            last_l0_at=now - 20 * 60_000,    # outside 10min l0 gap
        )
        l1 = _make_thought("t1", Level.L1, "读日志", created_at=now - 60_000)
        l0 = _make_thought("t0", Level.L0, "发句早安", created_at=now - 60_000)

        # L0 bypasses 45min task gap
        d1 = pol.select(now, ctrl, dsp, [l1, l0], last_owner_active_ms=0)
        self.assertTrue(d1.fire)
        assert d1.thought is not None
        self.assertEqual(d1.thought.id, "t0")

        # If owner spoke 3 min ago, L0 skips due to l0_activity; L1 still blocked by min_gap
        d2 = pol.select(now, ctrl, dsp, [l1, l0], last_owner_active_ms=now - 3 * 60_000)
        self.assertFalse(d2.fire)
        self.assertEqual(d2.reason, "l0_activity")

    def test_scoring_rewards_resonance_urgency_and_percepts(self) -> None:
        now = ts(14, 0)
        strat = DefaultScoringStrategy()
        plain = _make_thought("aaa", Level.L1, "整理笔记", created_at=now)
        boosted = _make_thought("aaa", Level.L1, "今天整理笔记", created_at=now)
        boosted.seen_count = 3
        boosted.percept_ids = ("p1",)
        self.assertGreater(strat.score(boosted, now), strat.score(plain, now))
