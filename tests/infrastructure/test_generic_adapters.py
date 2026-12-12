"""Unit tests for built-in host-agnostic adapters and AdapterRegistry."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mind.infrastructure.adapters import (
    AdapterRegistry,
    CommandAgentRuntime,
    CommandNotifier,
    JsonlConversationSource,
    NoopAgentRuntime,
    NullConversationSource,
    StdoutNotifier,
)
from tests.fakes import ts


class TestGenericAdapters(unittest.TestCase):
    def test_noop_stdout_and_null_adapters(self) -> None:
        rt = NoopAgentRuntime(model="demo/model")
        self.assertEqual(rt.preferred_model(), "demo/model")
        self.assertTrue(rt.dispatch_think("r1", "prompt", None))
        self.assertTrue(rt.dispatch_exec("t1", "prompt", None))
        self.assertTrue(rt.dispatch_ask("r2", "prompt", None))
        self.assertTrue(rt.dispatch_report("2026-12-12", "prompt", None))
        self.assertEqual(rt.maintenance_cleanup(1000, 2000), {"removed": [], "reset_sessions": []})

        notifier = StdoutNotifier(channel="stdout")
        dry = notifier.send("hello", dry_run=True)
        self.assertTrue(dry.ok and dry.dry_run)
        self.assertEqual(dry.detail["message"], "hello")

        conv = NullConversationSource()
        self.assertEqual(conv.get_last_owner_active_ms(), 0)
        self.assertIn("暂无", conv.format_recent_chat(ts(10)))

    def test_command_runtime_dispatch_and_failure(self) -> None:
        rt_empty = CommandAgentRuntime()
        self.assertFalse(rt_empty.dispatch_think("r1", "hi", None))

        rt = CommandAgentRuntime(
            think_cmd=["host-cli", "run", "{kind}", "{id}", "{model}"],
            cleanup_cmd=["host-cli", "cleanup", "{stale_age_ms}"],
            model="custom/m1",
        )
        with mock.patch("mind.infrastructure.adapters.command.subprocess.run") as mrun:
            mrun.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            self.assertTrue(rt.dispatch_think("run-9", "think prompt", None))
            argv = mrun.call_args.args[0]
            self.assertEqual(argv, ["host-cli", "run", "think", "run-9", "custom/m1"])
            self.assertEqual(mrun.call_args.kwargs["input"], "think prompt")

            mrun.return_value = mock.Mock(returncode=1, stdout="", stderr="boom")
            self.assertFalse(rt.dispatch_exec("tid-1", "exec prompt", None))

            mrun.return_value = mock.Mock(
                returncode=0,
                stdout='{"removed": ["j1"], "reset_sessions": []}',
                stderr="",
            )
            cleaned = rt.maintenance_cleanup(60_000, 999_000)
            self.assertEqual(cleaned["removed"], ["j1"])

    def test_command_notifier_dry_run_and_send(self) -> None:
        notifier = CommandNotifier(
            ["notify-cli", "--to", "{owner_id}", "--ch", "{channel}"],
            channel="webhook",
            owner_id="user-42",
        )
        dry = notifier.send("ping", dry_run=True)
        self.assertTrue(dry.ok and dry.dry_run)
        self.assertEqual(dry.detail["command"], ["notify-cli", "--to", "user-42", "--ch", "webhook"])

        with mock.patch("mind.infrastructure.adapters.command.subprocess.run") as mrun:
            mrun.return_value = mock.Mock(
                returncode=0,
                stdout='{"message_id": "msg-99"}',
                stderr="",
            )
            sent = notifier.send("ping", dry_run=False)
            self.assertTrue(sent.ok)
            self.assertEqual(sent.message_id, "msg-99")
            self.assertEqual(sent.channel, "webhook")

            mrun.return_value = mock.Mock(returncode=2, stdout="", stderr="network error")
            failed = notifier.send("ping", dry_run=False)
            self.assertFalse(failed.ok)
            self.assertIn("network error", failed.error)

    def test_jsonl_conversation_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "chat.jsonl"
            t1 = ts(9, 30)
            t2 = ts(9, 35)
            p.write_text(
                "\n".join([
                    json.dumps({"role": "user", "content": "你好", "ts": t1}),
                    "not-json",
                    json.dumps({"role": "assistant", "content": "在的", "ts": t2}),
                ]) + "\n",
                encoding="utf-8",
            )
            src = JsonlConversationSource(p, owner_name="Alice", agent_name="Bot")
            self.assertEqual(src.get_last_owner_active_ms(), t1)
            formatted = src.format_recent_chat(ts(10, 0))
            self.assertIn("Alice", formatted)
            self.assertIn("Bot: 在的", formatted)
            self.assertNotIn("Leng", formatted)

    def test_adapter_registry_rejects_unknown_names(self) -> None:
        reg = AdapterRegistry()
        fake_cfg = mock.Mock()
        fake_cfg.runtime.adapter = "missing"
        fake_cfg.notifier.adapter = "missing"
        fake_cfg.conversation.adapter = "missing"
        with self.assertRaises(ValueError):
            reg.create_conversation(fake_cfg)
        with self.assertRaises(ValueError):
            reg.create_notifier(fake_cfg)
        with self.assertRaises(ValueError):
            reg.create_runtime(fake_cfg, NullConversationSource())
