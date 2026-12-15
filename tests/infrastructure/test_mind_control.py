"""Verify the root skill entry point and its documented CLI examples."""

from __future__ import annotations

import re
import shlex
import unittest
from pathlib import Path

from mind.cli import _build_parser

SOURCE = Path(__file__).resolve().parents[2] / "SKILL.md"


class TestMindControl(unittest.TestCase):
    def test_root_skill_identity(self) -> None:
        header, metadata, body = SOURCE.read_text(encoding="utf-8").split("---", 2)
        self.assertEqual(header, "")
        self.assertRegex(metadata, r"(?m)^name: mind-control$")
        self.assertTrue(body.strip())

    def test_documented_examples_use_existing_commands(self) -> None:
        parser = _build_parser()
        commands = {
            "status",
            "dispatch",
            "ledger",
            "pause",
            "resume",
            "direction",
            "perceive",
            "senses",
            "drop",
            "approve",
            "feedback",
            "set-level",
        }
        seen = set()
        for command in re.findall(r"`([^`\n]+)`", SOURCE.read_text(encoding="utf-8")):
            if command.strip() and command.split()[0] in commands:
                args = parser.parse_args(shlex.split(command))
                seen.add(args.cmd)
                if args.cmd == "dispatch":
                    self.assertTrue(args.dry_run)
        self.assertEqual(seen, commands)
