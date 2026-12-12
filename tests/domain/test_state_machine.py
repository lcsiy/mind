"""Domain state machine tests."""
from __future__ import annotations

import unittest

from mind.domain.models import Level, Thought, ThoughtStatus
from mind.domain.state_machine import InvalidStateTransition, transition


def _thought(status: ThoughtStatus = ThoughtStatus.PENDING) -> Thought:
    return Thought(
        id="abc123def456",
        date="2026-12-12",
        level=Level.L1,
        content="test content",
        source="test",
        status=status,
        created_at=1000,
        updated_at=1000,
        last_seen_at=1000,
        expires_at=100_000,
    )


class TestStateMachine(unittest.TestCase):
    def test_valid_execution_and_completion(self) -> None:
        t = _thought()
        t.lease_until = 5000
        self.assertTrue(transition(t, ThoughtStatus.EXECUTING, 2000, "运行"))
        self.assertEqual(t.lease_until, 5000)

        self.assertTrue(transition(t, ThoughtStatus.DONE, 3000, ""))
        self.assertEqual(t.status, ThoughtStatus.DONE)
        self.assertEqual(t.done_at, 3000)
        self.assertEqual(t.lease_until, 0)

    def test_illegal_transition_raises(self) -> None:
        t = _thought(ThoughtStatus.DONE)
        with self.assertRaises(InvalidStateTransition):
            transition(t, ThoughtStatus.EXECUTING, 2000)

    def test_idempotent_same_state(self) -> None:
        t = _thought(ThoughtStatus.PENDING)
        self.assertFalse(transition(t, ThoughtStatus.PENDING, 2000, ""))
        self.assertTrue(transition(t, ThoughtStatus.PENDING, 2000, "重试"))
        self.assertEqual(t.status_reason, "重试")
