"""Synthetic inbox → public search topics → single-use ambient perception."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from mind.bootstrap import build_container
from mind.domain.policies.interests import LIFETIME_MS, update_interests
from tests.fakes import FakeRuntime, ts


class InterestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, MIND_HOME=str(self.root)))
        self.config = self.root / "test.toml"
        prompts = Path(__file__).resolve().parents[2] / "config/prompts"
        self.config.write_text(
            f'[mind]\nprompts_dir = "{prompts}"\n[similarity]\nuse_embeddings = false\n'
            "[perception]\nexternal_sample_prob = 0.0\n[senses.bilibili]\n"
            'use_mind_interests = true\ncall_script = "call.py"\nkeywords = ["unused"]\nmax_items = 2\n'
        )
        self.app = build_container(self.config)
        self.path = self.app.config.data_dir / "public-interests.json"
        self.inbox = self.app.config.inbox_dir
        self.inbox.mkdir(exist_ok=True)

    def ingest(self, name: str, payload: dict, now: int) -> dict:
        (self.inbox / f"{name}.json").write_text(json.dumps(payload))
        return self.app.ideation.ingest_inbox(now_ms=now)

    def test_only_explicit_topics_after_commit(self) -> None:
        payload = {"thoughts": [], "public_interests": ["星图  测绘", "Owner 私事"]}
        with closing(sqlite3.connect(self.app.config.db_path)) as db:
            db.execute("""CREATE TRIGGER fail_marker BEFORE INSERT ON kv_state
            WHEN NEW.key = 'processed_inbox' BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.ingest("first", payload, ts(10))
        self.assertFalse(self.path.exists())
        with closing(sqlite3.connect(self.app.config.db_path)) as db:
            db.execute("DROP TRIGGER fail_marker")
        self.assertEqual(self.ingest("first", payload, ts(10))["total"], 0)
        self.ingest("first", payload, ts(11))
        self.assertEqual(
            json.loads(self.path.read_text()), [{"topic": "星图 测绘", "at_ms": ts(10)}]
        )
        self.ingest("next", {"thoughts": [{"content": "内部短句"}]}, ts(10) + LIFETIME_MS)
        self.assertEqual(json.loads(self.path.read_text()), [])

    def test_sanitization_and_rotation(self) -> None:
        for bad in ["a@b", "BV1abcdefghi", "账号", "../test", "123-456", "a" * 21, 1, None]:
            self.assertEqual(update_interests([], [bad], 0), [])
        records: list[dict] = []
        for n in range(9):
            records = update_interests(records, [f"观测 {n}", f"观测 {n}", "第三项"], n)
        self.assertEqual([r["topic"] for r in records], [f"观测 {n}" for n in range(3, 9)])

    def test_disabled(self) -> None:
        self.config.write_text(self.config.read_text() + "enabled = false\n")
        app = build_container(self.config)
        self.assertIsNone(app.ideation.interests_path)
        (self.inbox / "off.json").write_text('{"thoughts":[],"public_interests":["星图"]}')
        app.ideation.ingest_inbox(now_ms=ts(10))
        self.assertFalse(self.path.exists())

    def test_ambient_is_single_use_and_cannot_trigger_notify(self) -> None:
        script = self.root / "call.py"
        script.write_text(
            'import json,sys\nassert sys.argv[1]=="bili_recommend"\n'
            'assert json.loads(sys.argv[2])=={"mode":"sense","ps":2}\n'
            'print(json.dumps({"mode":"sense","ok":True,"videos":[{"bvid":"BV1abcdefghi",'
            '"title":"模拟天空","author":"测试","source":"recommend","description":"冗长描述"}]}))'
        )
        bundle = self.app.perception.perceive(force_sense="bilibili", now_ms=ts(10))
        self.assertFalse(bundle.errors)
        (item,) = bundle.external_percepts
        self.assertNotIn("冗长描述", item.summary)
        self.assertFalse(self.app.perception.percepts.list_recent(ts(10)))
        raw = {"level": "L0", "content": "推荐某个视频", "percept_ids": [item.id]}
        self.assertEqual(self.ingest("f", {"thoughts": [raw]}, ts(10))["observing"], 1)
        self.assertFalse(self.app.dispatch.maybe_dispatch(now_ms=ts(10))["fire"])
        runtime = FakeRuntime()
        self.app.ideation.runtime = runtime
        self.app.ideation.maybe_pulse(now_ms=ts(11), force=True)
        self.assertIn("public_interests", runtime.think_calls[0][1])
        self.assertNotIn("模拟天空", runtime.think_calls[0][1])
        self.assertNotIn("推荐某个视频", runtime.think_calls[0][1])
        blocked = dict(raw, level="L3", content="越界动作")
        self.assertEqual(self.ingest("redline", {"thoughts": [blocked]}, ts(11))["dropped"], 1)
        script.write_text("print('{\"videos\":[]}')")
        self.assertIn(
            "bilibili", self.app.perception.perceive(force_sense="bilibili", now_ms=ts(11)).errors
        )
