"""Deterministic checks for value, decay, independent lanes and quota."""

from __future__ import annotations

import unittest
from dataclasses import replace

from mind.domain.models import (
    ControlState,
    DispatchState,
    Level,
    Thought,
    ThoughtStatus,
)
from mind.domain.policies.dispatch import DispatchConfig, DispatchPolicy
from mind.domain.policies.funnel import FunnelPolicy
from mind.domain.policies.scoring import DefaultScoringStrategy
from mind.domain.state_machine import InvalidStateTransition, transition
from tests.fakes import ts


class TestFunnel(unittest.TestCase):
    def setUp(self) -> None:
        self.now = ts(10)
        self.policy = DispatchPolicy(DispatchConfig(), DefaultScoringStrategy())
        self.state = DispatchState(day="2026-12-12")
        self.task = Thought(
            "idea",
            self.state.day,
            Level.L1,
            "今天马上检查数据",
            "test",
            ThoughtStatus.PENDING,
            self.now,
            self.now,
            self.now,
            self.now + 86_400_000,
            percept_ids=("unverified",),
        )

    def select(self, *tasks: Thought, minutes: int = 0):
        return self.policy.select(
            self.now + minutes * 60_000,
            ControlState(),
            self.state,
            list(tasks),
            0,
        )

    def test_empty_slot_and_urgent_words_do_not_make_an_action(self) -> None:
        self.assertEqual(self.select(self.task).reason, "l1_low_value")
        self.assertEqual(self.select(self.task, minutes=719).reason, "l1_low_value")
        self.assertEqual(self.select(self.task, minutes=720).reason, "l1_stale")
        self.assertFalse(self.select(replace(self.task, status=ThoughtStatus.OBSERVING)).fire)

    def test_decay_and_feedback(self) -> None:
        t = replace(self.task, seen_count=2)
        self.assertTrue(self.select(t, minutes=360).fire)
        self.assertEqual(self.select(t, minutes=361).reason, "l1_low_value")
        t.feedback.append({"ts": ts(16), "vote": "up"})
        self.assertTrue(self.select(t, minutes=361).fire)
        t.feedback.append({"ts": ts(16, 1), "vote": "down"})
        self.assertEqual(self.select(t, minutes=361).reason, "l1_negative_feedback")
        self.assertFalse(self.select(replace(t, attempts=1), minutes=361).fire)
        t.feedback.append({"ts": ts(16, 1), "vote": "up"})
        self.assertTrue(self.select(t, minutes=361).fire)

    def test_observations_cannot_be_promoted_in_place(self) -> None:
        note = replace(self.task, id="obs-test", status=ThoughtStatus.OBSERVING)
        with self.assertRaises(InvalidStateTransition):
            transition(note, ThoughtStatus.PENDING, self.now)
        malformed = replace(note, status=ThoughtStatus.PENDING, seen_count=3)
        self.assertFalse(self.select(malformed).fire)
        self.assertEqual(self.policy.snapshot([malformed], self.state, self.now)["qualified"], 0)

    def test_budget_and_lane_isolation(self) -> None:
        self.state.l1_count = 4
        t = replace(self.task, seen_count=6)
        self.assertEqual(self.select(t).reason, "l1_budget")
        approved = replace(t, id="approved", level=Level.L2, approved=True)
        msg = replace(self.task, id="msg", level=Level.L0)
        self.assertIs(self.select(approved, t, msg).thought, msg)
        self.assertIs(self.select(t, approved, msg, minutes=16).thought, approved)
        self.assertFalse(self.select(replace(approved, approved=False)).fire)
        self.assertFalse(self.select(replace(t, level=Level.L3)).fire)
        self.state.l1_count = 0
        self.assertIs(self.select(t, approved).thought, approved)

    def test_retry_and_disabled_limits(self) -> None:
        retry = replace(self.task, attempts=1)
        self.assertTrue(self.select(retry).fire)
        self.assertFalse(self.select(replace(retry, attempts=2)).fire)
        self.state.l1_count = 4
        self.assertFalse(self.select(retry).fire)
        self.policy = DispatchPolicy(
            DispatchConfig(max_l1_per_day=0),
            DefaultScoringStrategy(),
            FunnelPolicy(min_value=0),
        )
        self.assertTrue(self.select(self.task).fire)
        self.state.last_task_at = self.now
        self.assertEqual(self.select(self.task, minutes=44).reason, "min_gap")
        self.assertTrue(self.select(self.task, minutes=45).fire)

    def test_invalid_settings(self) -> None:
        for bad in (-1, float("nan")):
            with self.assertRaises(ValueError):
                FunnelPolicy(min_value=bad)
        with self.assertRaises(ValueError):
            FunnelPolicy(half_life_hours=0)
        with self.assertRaises(ValueError):
            FunnelPolicy(idle_hours=0)
        with self.assertRaises(ValueError):
            FunnelPolicy(resonance_gap_min=0)
        with self.assertRaises(ValueError):
            DispatchConfig(max_l1_per_day=-1)
