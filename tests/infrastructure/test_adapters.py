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
from mind.infrastructure.adapters.openclaw.cli_client import (
    CliResult,
    OpenClawCliClient,
    resolve_openclaw_binary,
)
from mind.infrastructure.adapters.openclaw.notifier import OpenClawNotifier
from mind.infrastructure.adapters.openclaw.runtime import OpenClawAgentRuntime
from mind.infrastructure.adapters.openclaw.session_reader import (
    OpenClawSessionReader,
    _decompress_zstd,
)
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

            reader = OpenClawSessionReader(
                db_path,
                mkey,
                "ou_test",
                owner_name="Alice",
                agent_name="Bot",
            )
            self.assertEqual(reader.get_main_session_model(), "acp-antigravity/gemini-4-hydrogen")
            self.assertEqual(reader.get_last_owner_active_ms(), 1797000000000)
            chat = reader.format_recent_chat(1797000060000)
            self.assertIn("Alice", chat)
            self.assertIn("Bot: 抱抱你", chat)
            self.assertIn("今天有点累", chat)
            self.assertNotIn("Leng", chat)
            self.assertNotIn("备份完成", chat)

            # Empty owner_id must not falsely match arbitrary senderId
            anon_reader = OpenClawSessionReader(db_path, mkey, "")
            self.assertFalse(anon_reader._is_owner_user_msg({"role": "user", "__openclaw": {"senderId": "ou_other"}}))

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

    def test_resolve_openclaw_binary_falls_back_to_older_valid_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            v_old = home / "openclaw/.openclaw/tools/node-v24.0.0"
            (v_old / "bin").mkdir(parents=True)
            (v_old / "lib/node_modules/openclaw/dist").mkdir(parents=True)
            node_old = v_old / "bin/node"
            node_old.write_text("#!/bin/sh\n", encoding="utf-8")
            node_old.chmod(0o755)
            entry_old = v_old / "lib/node_modules/openclaw/dist/index.js"
            entry_old.write_text("", encoding="utf-8")

            # Newer directory exists but lacks openclaw dist
            v_new = home / "openclaw/.openclaw/tools/node-v26.0.0/bin"
            v_new.mkdir(parents=True)
            (v_new / "node").write_text("#!/bin/sh\n", encoding="utf-8")
            (v_new / "node").chmod(0o755)

            resolved = resolve_openclaw_binary(home)
            self.assertEqual(resolved, (str(node_old), str(entry_old)))

    def test_get_embedding_filters_by_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteStore(Path(tmp) / "mind.db")
            store.save_embedding("t1", "model-a", [0.1, 0.2], 1000)
            self.assertEqual(store.get_embedding("t1", model="model-a"), [0.1, 0.2])
            self.assertIsNone(store.get_embedding("t1", model="model-b"))

    def test_decompress_zstd_raises_when_no_backend(self) -> None:
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name in ("compression", "zstandard") or name.startswith("compression."):
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        with mock.patch.object(builtins, "__import__", side_effect=fake_import):
            with self.assertRaises(RuntimeError):
                _decompress_zstd(b"dummy")

    def test_openclaw_notifier_and_runtime(self) -> None:
        cli = mock.Mock()
        cli.send_message.return_value = CliResult(
            ok=True,
            returncode=0,
            stdout='{"payload": {"messageId": "om_999"}}',
            stderr="",
            data={"payload": {"messageId": "om_999"}},
        )
        notifier = OpenClawNotifier(cli, channel="slack", target="U123")
        res = notifier.send("hello", dry_run=False)
        self.assertTrue(res.ok)
        self.assertEqual(res.channel, "slack")
        self.assertEqual(res.message_id, "om_999")
        cli.send_message.assert_called_once_with(
            channel="slack",
            target="U123",
            message="hello",
            dry_run=False,
        )

        # Validation when channel or target is empty
        bad = OpenClawNotifier(cli, channel="", target="U123").send("hi")
        self.assertFalse(bad.ok)

        sessions = mock.Mock()
        sessions.get_main_session_model.return_value = "acp-antigravity/gemini-4-hydrogen"
        cli.cron_add.return_value = CliResult(ok=True, returncode=0, stdout="{}", stderr="", data={})
        cli.cron_list.return_value = [
            {"id": "j1", "name": "mind-run-think-1", "enabled": True, "createdAtMs": 1000},
            {"id": "j2", "name": "other-job", "enabled": False, "createdAtMs": 1000},
        ]
        cli.cron_rm.return_value = CliResult(ok=True, returncode=0, stdout="", stderr="", data={})
        cli.sessions_delete.return_value = CliResult(ok=True, returncode=0, stdout="{}", stderr="", data={})

        rt = OpenClawAgentRuntime(
            cli,
            sessions,
            think_session_key="agent:main:mind-think",
            ask_session_key="agent:main:mind-ask",
        )
        self.assertEqual(rt.preferred_model(), "acp-antigravity/gemini-4-hydrogen")
        self.assertTrue(rt.dispatch_think("r1", "prompt", "acp-antigravity/gemini-4-hydrogen"))
        self.assertEqual(cli.cron_add.call_args.kwargs["session"], "session:agent:main:mind-think")
        self.assertEqual(cli.cron_add.call_args.kwargs["tools"], "*")

        cleaned = rt.maintenance_cleanup(stale_age_ms=3600_000, now_ms=10_000_000)
        self.assertEqual(len(cleaned["removed"]), 1)
        self.assertEqual(cleaned["removed"][0]["id"], "j1")
        self.assertEqual(len(cleaned["reset_sessions"]), 2)

        # Also verify top-level messageId returned directly by gateway RPC send
        cli.send_message.return_value = CliResult(
            ok=True,
            returncode=0,
            stdout='{"runId": "r1", "messageId": "om_top", "channel": "feishu"}',
            stderr="",
            data={"runId": "r1", "messageId": "om_top", "channel": "feishu"},
        )
        top_res = OpenClawNotifier(cli, channel="feishu", target="ou_1").send("hi")
        self.assertTrue(top_res.ok)
        self.assertEqual(top_res.message_id, "om_top")

    def test_openclaw_cli_send_message_uses_gateway_rpc_and_local_dry_run(self) -> None:
        client = OpenClawCliClient()
        with mock.patch.object(client, "run") as mrun:
            dry = client.send_message(
                channel="feishu",
                target="ou_1",
                message="hello",
                dry_run=True,
                idempotency_key="idem-1",
            )
            mrun.assert_not_called()
            self.assertTrue(dry.ok)
            assert dry.data is not None
            self.assertEqual(dry.data["via"], "gateway-rpc")
            self.assertTrue(dry.data["dryRun"])
            self.assertEqual(dry.data["idempotencyKey"], "idem-1")

            mrun.return_value = CliResult(
                ok=True,
                returncode=0,
                stdout='{"runId": "r1", "messageId": "om_abc", "channel": "feishu"}',
                stderr="",
                data={"runId": "r1", "messageId": "om_abc", "channel": "feishu"},
            )
            sent = client.send_message(
                channel="feishu",
                target="ou_1",
                message="hello",
                dry_run=False,
                idempotency_key="idem-2",
            )
            self.assertTrue(sent.ok)
            args = mrun.call_args.args
            self.assertEqual(args[:3], ("gateway", "call", "send"))
            self.assertEqual(args[3], "--params")
            payload = json.loads(args[4])
            self.assertEqual(
                payload,
                {
                    "channel": "feishu",
                    "to": "ou_1",
                    "message": "hello",
                    "idempotencyKey": "idem-2",
                },
            )
            self.assertEqual(args[5:], ("--timeout", "30000", "--json"))
