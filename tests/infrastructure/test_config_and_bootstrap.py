"""Unit tests for host-agnostic config, bootstrap, MarkdownBankProjector, and CLI."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mind.cli import _build_parser, main as cli_main
from mind.bootstrap import build_container
from mind.domain.models import Level, Thought, ThoughtStatus
from mind.infrastructure.adapters.noop import (
    NoopAgentRuntime,
    NullConversationSource,
    StdoutNotifier,
)
from mind.infrastructure.config import MindSettings, load_config
from mind.infrastructure.persistence.markdown_bank import MarkdownBankProjector
from mind.shared.templates import render_template
from tests.fakes import ts


class TestConfigAndBootstrap(unittest.TestCase):
    def test_defaults_have_no_personal_identity_or_openclaw_paths(self) -> None:
        self.assertEqual(MindSettings.owner_name, "Owner")
        self.assertEqual(MindSettings.agent_name, "Assistant")
        self.assertEqual(MindSettings.owner_id, "")
        self.assertEqual(MindSettings.channel, "direct_message")
        self.assertNotIn("openclaw", str(MindSettings.bank_path).lower())
        self.assertNotIn("openclaw", str(MindSettings.workspace_dir).lower())

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MIND_HOME": tmp}, clear=False):
                cfg = load_config(Path(tmp) / "missing.toml")
            self.assertEqual(cfg.runtime.adapter, "noop")
            self.assertEqual(cfg.notifier.adapter, "stdout")
            self.assertEqual(cfg.conversation.adapter, "none")
            self.assertEqual(cfg.mind.prompts_dir, Path(tmp).resolve() / "config" / "prompts")

    def test_load_config_parses_openclaw_subtables_and_custom_prompts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_file = root / "custom.toml"
            cfg_file.write_text(
                "\n".join([
                    "[mind]",
                    'owner_name = "Bob"',
                    'agent_name = "Nova"',
                    'owner_id = "user-9"',
                    'channel = "telegram"',
                    'prompts_dir = "custom_prompts"',
                    "",
                    "[runtime]",
                    'adapter = "openclaw"',
                    "[runtime.openclaw]",
                    'think_session_key = "agent:custom:think"',
                    "",
                    "[notifier]",
                    'adapter = "command"',
                    "[notifier.command]",
                    'command = ["echo", "{message}"]',
                    "",
                    "[conversation]",
                    'adapter = "jsonl"',
                    "[conversation.jsonl]",
                    'path = "data/history.jsonl"',
                ]),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"MIND_HOME": str(root)}, clear=False):
                cfg = load_config(cfg_file)
            self.assertEqual(cfg.mind.owner_name, "Bob")
            self.assertEqual(cfg.mind.agent_name, "Nova")
            self.assertEqual(cfg.prompts_dir, (root / "custom_prompts").resolve())
            self.assertEqual(cfg.runtime.adapter, "openclaw")
            self.assertEqual(cfg.runtime.options["think_session_key"], "agent:custom:think")
            self.assertEqual(cfg.notifier.adapter, "command")
            self.assertEqual(cfg.conversation.adapter, "jsonl")

    def test_standalone_bootstrap_and_conditional_bilibili_sense(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict(os.environ, {"MIND_HOME": str(root)}, clear=False):
                container = build_container(root / "nonexistent.toml")
            self.assertIsInstance(container.runtime, NoopAgentRuntime)
            self.assertIsInstance(container.notifier, StdoutNotifier)
            self.assertIsInstance(container.conversation, NullConversationSource)
            self.assertIsNone(container.registry.get("bilibili"))

            # When bilibili call_script is explicitly configured, it registers cleanly
            cfg_path = root / "with-bili.toml"
            cfg_path.write_text(
                '[senses.bilibili]\ncall_script = "scripts/bili.py"\n',
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"MIND_HOME": str(root)}, clear=False):
                c2 = build_container(cfg_path)
            self.assertIsNotNone(c2.registry.get("bilibili"))

    def test_markdown_bank_configurable_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bank = root / "bank.md"
            proj = MarkdownBankProjector(
                bank,
                root,
                bank_title="Idea Ledger",
                owner_name="Alice",
                archive_prefix="idea-archive",
            )
            now = ts(10, 0)
            t = Thought(
                id="abc123",
                date="2026-12-12",
                level=Level.L2,
                content="Try custom labels",
                source="test",
                status=ThoughtStatus.AWAITING,
                created_at=now,
                updated_at=now,
                last_seen_at=now,
                expires_at=now + 100_000,
            )
            proj.render_active([t])
            text = bank.read_text(encoding="utf-8")
            self.assertIn("# Idea Ledger", text)
            self.assertIn("待 Alice 决策", text)
            self.assertNotIn("Leng", text)

            arch = proj.append_archive([t], now)
            self.assertIsNotNone(arch)
            self.assertEqual(Path(arch).name, "idea-archive-2026-12.md")
            self.assertIn("# Idea Ledger归档", Path(arch).read_text(encoding="utf-8"))

    def test_cli_help_and_standalone_commands(self) -> None:
        help_text = _build_parser().format_help()
        self.assertNotIn("openclaw", help_text.lower())
        self.assertNotIn("feishu", help_text.lower())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict(os.environ, {"MIND_HOME": str(root)}, clear=False):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli_main(["--config", str(root / "none.toml"), "status"])
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(buf.getvalue())["ok"])

                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = cli_main([
                        "--config",
                        str(root / "none.toml"),
                        "send",
                        "--message",
                        "hello world",
                        "--dry-run",
                    ])
                self.assertEqual(rc2, 0)
                sent = json.loads(buf2.getvalue())
                self.assertTrue(sent["ok"])
                self.assertEqual(sent["channel"], "stdout")
                self.assertTrue(sent["dry_run"])

    def test_tracked_prompts_and_example_configs_are_host_agnostic(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        prompts_dir = repo_root / "config" / "prompts"
        sample_vars = {
            "RUN_ID": "r1",
            "INBOX_PATH": "/tmp/inbox.json",
            "DIRECTION": "Explore",
            "ACTIVE_SUMMARY": "0 pending",
            "RECENT_CHAT": "Alice: hi",
            "PERCEPTS": "none",
            "ID": "abc123",
            "LEVEL": "L0",
            "DATE": "2026-12-12",
            "SOURCE": "chat",
            "CONTENT": "Say hi",
            "RESULT_PATH": "/tmp/res.json",
            "ITEMS": "- `abc123` [L2] item",
            "LEDGER_PATH": "/tmp/ledger.md",
            "OWNER_NAME": "Alice",
            "AGENT_NAME": "Nova",
            "OWNER_ID": "user-1",
            "CHANNEL": "webhook",
            "BANK_PATH": "/tmp/bank.md",
            "MIND_BIN": "/usr/local/bin/mind",
        }
        for name in ("think.md", "execute.md", "ask.md", "report.md"):
            raw = (prompts_dir / name).read_text(encoding="utf-8")
            self.assertNotIn("Leng", raw)
            self.assertNotIn("飞书", raw)
            self.assertNotIn("想法银行", raw)
            rendered = render_template(raw, sample_vars)
            self.assertNotIn("{{", rendered)

        generic_cfg = load_config(repo_root / "config" / "mind.example.toml")
        self.assertEqual(generic_cfg.runtime.adapter, "noop")
        self.assertEqual(generic_cfg.notifier.adapter, "stdout")
        self.assertEqual(generic_cfg.conversation.adapter, "none")

        oc_cfg = load_config(repo_root / "config" / "examples" / "openclaw.toml")
        self.assertEqual(oc_cfg.runtime.adapter, "openclaw")
        self.assertEqual(oc_cfg.notifier.adapter, "openclaw")
        self.assertEqual(oc_cfg.conversation.adapter, "openclaw")

    def test_relative_mind_home_does_not_double_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = Path.cwd()
            try:
                os.chdir(tmp)
                inst = Path(tmp) / "instance"
                inst.mkdir()
                with mock.patch.dict(os.environ, {"MIND_HOME": "instance"}, clear=False):
                    cfg = load_config()
                resolved_inst = inst.resolve()
                self.assertEqual(cfg.home, resolved_inst)
                self.assertEqual(cfg.data_dir, resolved_inst / "data")
                self.assertEqual(cfg.db_path, resolved_inst / "data" / "mind.db")
                self.assertEqual(cfg.prompts_dir, resolved_inst / "config" / "prompts")
                self.assertEqual(cfg.config_path, resolved_inst / "config" / "mind.toml")
            finally:
                os.chdir(old_cwd)
