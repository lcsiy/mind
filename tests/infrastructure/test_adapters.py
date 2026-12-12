"""Infrastructure adapter tests (SqliteStore, SessionReader zstd, Senses)."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from compression import zstd
from pathlib import Path
from unittest import mock

from mind.domain.models import Level, SenseContext, Thought, ThoughtStatus
from mind.infrastructure.openclaw.session_reader import OpenClawSessionReader
from mind.infrastructure.persistence.sqlite_store import SqliteStore
from mind.infrastructure.senses.bilibili import BilibiliSense
from mind.infrastructure.senses.command_sense import CommandSense
from tests.fakes import ts


class TestAdapters(unittest.TestCase):
    def test_sqlite_prefix_lookup_and_embedding_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteStore(Path(tmp) / "mind.db")
            now = ts(12, 0)
            t1 = Thought(
                id="deadbeef1111",
                date="2026-12-12",
                level=Level.L1,
                content="归档条目",
                source="test",
                status=ThoughtStatus.DONE,
                created_at=now - 10_000_000,
                updated_at=now - 10_000_000,
                last_seen_at=now - 10_000_000,
                expires_at=now + 10_000_000,
                archived=True,
                archived_at=now - 8 * 86_400_000,
            )
            t2 = Thought(
                id="cafebabe2222",
                date="2026-12-12",
                level=Level.L1,
                content="活跃条目",
                source="test",
                status=ThoughtStatus.PENDING,
                created_at=now,
                updated_at=now,
                last_seen_at=now,
                expires_at=now + 10_000_000,
            )
            store.save_many([t1, t2])
            store.save_embedding(t1.id, "qwen", [0.1, 0.2], now)
            store.save_embedding(t2.id, "qwen", [0.3, 0.4], now)

            self.assertEqual(store.find_by_prefix("dead").id, t1.id)
            pruned = store.prune_archived_embeddings(now - 7 * 86_400_000)
            self.assertEqual(pruned, 1)
            self.assertIsNone(store.get_embedding(t1.id))
            self.assertEqual(store.get_embedding(t2.id), [0.3, 0.4])

    def test_session_reader_supports_zstd_and_model_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "oc.sqlite"
            conn = sqlite3.connect(str(db_path))
            conn.executescript("""
                CREATE TABLE session_nodes (
                    session_key TEXT PRIMARY KEY,
                    current_session_id TEXT,
                    entry_json TEXT
                );
                CREATE TABLE session_windows (
                    session_key TEXT,
                    session_id TEXT,
                    created_at INTEGER
                );
                CREATE TABLE transcript_events (
                    session_id TEXT,
                    seq INTEGER,
                    created_at INTEGER,
                    message_role TEXT,
                    event_json TEXT,
                    event_zstd BLOB
                );
            """)
            mkey = "agent:main:feishu:direct:ou_test"
            conn.execute(
                "INSERT INTO session_nodes VALUES (?, ?, ?)",
                (
                    mkey,
                    "sid-1",
                    json.dumps({
                        "providerOverride": "acp-antigravity",
                        "modelOverride": "gemini-4-hydrogen",
                    }),
                ),
            )
            ev1 = json.dumps({
                "message": {
                    "role": "user",
                    "content": "今天有点累",
                    "__openclaw": {"senderIsOwner": True, "senderId": "ou_test"},
                }
            }).encode("utf-8")
            ev2 = json.dumps({
                "message": {
                    "role": "assistant",
                    "content": "抱抱你",
                    "model": "gemini-4-hydrogen",
                }
            }).encode("utf-8")
            ev3 = json.dumps({
                "message": {
                    "role": "assistant",
                    "content": "备份完成：ok",
                    "model": "automation-result",
                }
            }).encode("utf-8")
            conn.execute(
                "INSERT INTO transcript_events VALUES (?, ?, ?, ?, ?, ?)",
                ("sid-1", 1, 1797000000000, "user", None, zstd.compress(ev1)),
            )
            conn.execute(
                "INSERT INTO transcript_events VALUES (?, ?, ?, ?, ?, ?)",
                ("sid-1", 2, 1797000010000, "assistant", ev2.decode("utf-8"), None),
            )
            conn.execute(
                "INSERT INTO transcript_events VALUES (?, ?, ?, ?, ?, ?)",
                ("sid-1", 3, 1797000020000, "assistant", ev3.decode("utf-8"), None),
            )
            conn.commit()
            conn.close()

            reader = OpenClawSessionReader(db_path, mkey, "ou_test")
            self.assertEqual(reader.get_main_session_model(), "acp-antigravity/gemini-4-hydrogen")
            self.assertEqual(reader.get_last_owner_active_ms(), 1797000000000)
            chat = reader.format_recent_chat(1797000060000)
            self.assertIn("今天有点累", chat)
            self.assertIn("抱抱你", chat)
            self.assertNotIn("备份完成", chat)

    def test_bilibili_sense_parses_search_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "call.py"
            script.write_text("# stub", encoding="utf-8")
            sense = BilibiliSense(call_script=script, keywords=["DeepSeek"], max_items=2)
            sample = json.dumps({
                "keyword": "DeepSeek",
                "count": 2,
                "videos": [
                    {
                        "bvid": "BV1xx",
                        "title": "DeepSeek 视频",
                        "author": "UP主A",
                        "play": 1234,
                        "description": "简介文本",
                    }
                ],
            })
            with mock.patch("mind.infrastructure.senses.bilibili.subprocess.run") as mrun:
                mrun.return_value = mock.Mock(returncode=0, stdout=sample, stderr="")
                percepts = sense.perceive(SenseContext(now_ms=ts(10), day="2026-12-12"))
            self.assertEqual(len(percepts), 1)
            self.assertIn("DeepSeek 视频", percepts[0].summary)
            self.assertIn("BV1xx", percepts[0].summary)

    def test_command_sense_json_and_lines(self) -> None:
        sense = CommandSense(name="news", command=["echo", "ignored"], fmt="json", max_items=2)
        with mock.patch("mind.infrastructure.senses.command_sense.subprocess.run") as mrun:
            mrun.return_value = mock.Mock(returncode=0, stdout='["热点A", "热点B", "热点C"]', stderr="")
            percepts = sense.perceive(SenseContext(now_ms=ts(10), day="2026-12-12"))
        self.assertEqual([p.summary for p in percepts], ["热点A", "热点B"])
