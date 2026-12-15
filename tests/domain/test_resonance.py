"""Scope must agree before semantic similarity can reinforce a task."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from mind.domain.models import Level, Thought, ThoughtStatus
from mind.domain.policies.filters import ResonanceFilter
from tests.fakes import FakeSimilarity, ts


def task(name: str, content: str) -> Thought:
    return Thought(
        name,
        "2026-12-12",
        Level.L1,
        content,
        "test",
        ThoughtStatus.PENDING,
        ts(9),
        ts(9),
        ts(9),
        ts(21),
    )


class TestResonance(unittest.TestCase):
    def setUp(self) -> None:
        self.sim = FakeSimilarity()
        self.rule = ResonanceFilter(self.sim, threshold=0.88)

    def test_conflict_even_at_high_similarity(self) -> None:
        for first, second in (
            ("上午开盘", "下午开盘"),
            ("下午开盘", "下午收盘"),
            ("早盘", "午后"),
            ("今日", "昨日"),
            ("12-12", "12月13日"),
            ("15:30", "15:45"),
            ("09:30–10:00", "09:30–11:30"),
            ("a/run.log", "b/run.log"),
            ("north.csv", "south.csv"),
            ("load_morning.log", "load_afternoon.log"),
            ("核查", "修正"),
            ("导出到 A.md", "导出到 B.md"),
        ):
            with self.subTest(first=first), patch.object(self.sim, "score", return_value=0.99):
                a, b = [task(s, f"{s} 库存记录，汇总条目写入 daily.md") for s in (first, second)]
                self.assertIsNone(self.rule.evaluate(a, [b], ts(10)))

    def test_skip_conflict_and_continue_search(self) -> None:
        new = task("new", "核对今天下午 run.log")
        wrong = task("wrong", "核对今天上午 run.log")
        right = task("right", "检查 12月12日 午后 run.log")
        with patch.object(self.sim, "score", return_value=0.89):
            match = self.rule.evaluate(new, [wrong, right], ts(10))
        assert match is not None
        self.assertEqual(match.canonical_id, "right")

    def test_full_file_sets_and_unspaced_chinese_names(self) -> None:
        for a, b in (
            ("核查 a.csv 和 b.csv，写入 out.md", "核查 a.csv 和 c.csv，写入 out.md"),
            ("核查北区.csv", "核查南区.csv"),
            ("核查目录/北区.csv", "核查目录/南区.csv"),
            ("为 `pkg_a/config.py` 添加输入校验", "为 `pkg_b/config.py` 添加输入校验"),
            ("核查 a.csv，写入 x.md 和 y.md", "核查 a.csv，写入 x.md 和 z.md"),
        ):
            with self.subTest(a=a), patch.object(self.sim, "score", return_value=0.99):
                self.assertIsNone(self.rule.evaluate(task("a", a), [task("b", b)], ts(10)))

    def test_same_required_inputs_ignore_order_and_optional_extra_output(self) -> None:
        with patch.object(self.sim, "score", return_value=0.93):
            first = task("a", "核查北区.csv 和 南区.csv，写入汇总.md")
            second = task("b", "检查 南区.csv 和 北区.csv，写入 汇总.md，必要时写入 backup.md")
            self.assertIsNotNone(self.rule.evaluate(second, [first], ts(10)))

    def test_cross_day_relative_dates(self) -> None:
        old = task("old", "核查今日的工作清单")
        new = replace(old, id="new", date="2026-12-13")
        self.assertIsNone(self.rule.evaluate(new, [old], ts(10, day=13)))
        with patch.object(self.sim, "score", return_value=0.99):
            yesterday = replace(new, content="核查昨日的工作清单")
            self.assertIsNotNone(self.rule.evaluate(yesterday, [old], ts(10, day=13)))

    def test_unanchored_and_unaffected_lanes(self) -> None:
        a, b = task("a", "整理实验笔记"), task("b", "归纳实验记录")
        with patch.object(self.sim, "score", return_value=0.89):
            self.assertIsNone(self.rule.evaluate(a, [b], ts(10)))
            for args in ({"level": Level.L0}, {"status": ThoughtStatus.OBSERVING}):
                a1 = replace(a, **args)
                b1 = replace(b, **args)
                self.assertIsNotNone(self.rule.evaluate(a1, [b1], ts(10)))
        with patch.object(self.sim, "score", return_value=0.90):
            self.assertIsNotNone(self.rule.evaluate(a, [b], ts(10)))

    def test_text_fallback_and_l0(self) -> None:
        # File names adjoining Chinese verbs must not absorb the action or time.
        with patch.object(self.sim, "score", return_value=0.99):
            self.assertIsNotNone(
                self.rule.evaluate(task("x", "核查load.csv"), [task("y", "检查load.csv")], ts(10))
            )
            self.assertIsNone(
                self.rule.evaluate(
                    task("x", "核查load.csv，写入a.md"),
                    [task("y", "检查load.csv，写入b.md")],
                    ts(10),
                )
            )
        a = task("a", "今天上午核查日志并汇总所有节点上的采集数据，写入 daily.md")
        b = replace(a, id="b", content=a.content.replace("上午", "下午"))
        self.assertIsNone(self.rule.evaluate(a, [b], ts(10)))
        self.assertIsNotNone(
            self.rule.evaluate(replace(a, level=Level.L0), [replace(b, level=Level.L0)], ts(10))
        )
