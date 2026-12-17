"""Contract checks against the scheduled-turn CLI, with no real gateway."""

from unittest.mock import Mock
import unittest

from mind.infrastructure.adapters.openclaw.cli_client import CliResult, OpenClawCliClient
from mind.infrastructure.adapters.openclaw.runtime import OpenClawAgentRuntime


class AcpContract(unittest.TestCase):
    def test_all_turns_inherit_tools_without_changing_routing(self):
        cli = OpenClawCliClient()
        cli.run = Mock(return_value=CliResult(True, 0, "", "", {"id": "test-job"}))
        for bounded in (False, True):
            rt = OpenClawAgentRuntime(cli, Mock(), bounded_turns=bounded)
            for model in ("acp-antigravity/test-model", "another/model", "primary"):
                for kind in ("think", "report", "review", "ask", "exec"):
                    with self.subTest(bounded=bounded, model=model, kind=kind):
                        dispatch = getattr(rt, f"dispatch_{kind}")
                        self.assertTrue(dispatch("run", "synthetic", model))
                        args = cli.run.call_args.args
                        light = kind == "review" or (bounded and kind in ("think", "report"))
                        session = "isolated"
                        if kind == "ask" or (kind == "think" and not bounded):
                            session = f"session:agent:main:mind-{kind}"
                        self.assertNotIn("--tools", args)
                        self.assertEqual("--light-context" in args, light)
                        self.assertEqual(args[args.index("--session") + 1], session)
                        self.assertEqual(args[args.index("--model") + 1], model)
                        self.assertIn("--no-deliver", args)
                        self.assertIn("--delete-after-run", args)
                        self.assertNotIn("--fallbacks", args)
        self.assertEqual(cli.run.call_count, 30)

    def test_receipts_are_scoped_and_sanitized(self):
        cli = Mock()
        cli.run.return_value = CliResult(
            True,
            0,
            "",
            "",
            {
                "entries": [
                    {"jobId": "other", "status": "ok"},
                    {
                        "jobId": "one",
                        "status": "error",
                        "error": "Google Antigravity cannot enforce this conversation's tool policy. private",
                    },
                    {"jobId": "two", "status": "ok"},
                    {"jobId": "three", "status": "error", "error": "timed out"},
                    {"jobId": "two", "status": "error"},
                ]
            },
        )
        rt = OpenClawAgentRuntime(cli, Mock())
        self.assertEqual(
            rt.receipts({"one", "two", "three"}),
            {"one": "tool_policy", "two": "ok", "three": "timeout"},
        )
        self.assertEqual(rt.receipts(set()), {})
        self.assertEqual(cli.run.call_count, 3)

    def test_registered_job_survives_process_restart_and_alerts_via_notifier(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from mind.bootstrap import build_container
        from mind.application.turn_monitor import turn_summary
        from tests.fakes import ts

        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, MIND_HOME=str(home)))
        config = home / "test.toml"
        prompts = Path(__file__).resolve().parents[2] / "config/prompts"
        config.write_text(
            f'[mind]\nowner_id="owner"\nprompts_dir="{prompts}"\n'
            '[runtime]\nadapter="openclaw"\n[runtime.openclaw]\nbounded_turns=true\nfailure_alerts=true\n'
            '[notifier]\nadapter="openclaw"\n[similarity]\nuse_embeddings=false\n'
            "[rhythm]\ntrigger_prob=1.0\ngap_jitter_min=0\n"
        )
        calls = []
        entries = []

        def run(*args):
            calls.append(args[:2])
            if args[:2] == ("cron", "add"):
                job = f"job-{len(entries) + 1}"
                entries.append({"jobId": job, "status": "error", "error": "synthetic failure"})
                return CliResult(True, 0, "", "", {"id": job})
            if args[:2] == ("cron", "runs"):
                return CliResult(True, 0, "", "", {"entries": entries})
            if args[:2] == ("gateway", "call"):
                return CliResult(True, 0, "", "", {"messageId": "mock"})
            raise AssertionError(args[:2])

        self.enterContext(patch.object(OpenClawCliClient, "run", side_effect=run))
        self.enterContext(
            patch.object(
                OpenClawAgentRuntime, "preferred_model", return_value="acp-antigravity/test-model"
            )
        )
        for now in (ts(10), ts(10, 1), ts(11), ts(11, 1), ts(11, 2)):
            with patch("mind.infrastructure.clock.SystemClock.now_ms", return_value=now):
                c = build_container(config)
                c.coordinator.tick(now_ms=now)
        summary = turn_summary(c.store, "2026-12-12")
        self.assertEqual(summary["today"]["think"], {"submitted": 2, "failed": 2})
        self.assertEqual(summary["alerts"], {"think": "sent"})
        self.assertEqual(calls.count(("gateway", "call")), 1)
        self.assertEqual(calls.count(("cron", "runs")), 2)
        self.assertNotIn("synthetic failure", str(summary))

    def test_busy_host_does_not_hide_failed_run(self):
        cli = Mock()

        def run(*args):
            if "--id" in args:
                self.assertEqual(args[args.index("--id") + 1], "mine")
                return CliResult(
                    True, 0, "", "", {"entries": [{"jobId": "mine", "status": "error"}]}
                )
            return CliResult(
                True,
                0,
                "",
                "",
                {
                    "hasMore": True,
                    "entries": [{"jobId": str(n), "status": "ok"} for n in range(100)],
                },
            )

        cli.run.side_effect = run
        rt = OpenClawAgentRuntime(cli, Mock())
        self.assertEqual(rt.receipts({"mine"}), {"mine": "host_error"})

    def test_bounded_turn_never_changes_model_when_preferred_is_unknown(self):
        cli = Mock()
        rt = OpenClawAgentRuntime(cli, Mock(), bounded_turns=True)
        submit = Mock()
        rt.on_submit = submit
        for fn in (rt.dispatch_think, rt.dispatch_report, rt.dispatch_review):
            self.assertFalse(fn("run", "test", None))
        cli.cron_add.assert_not_called()
        self.assertEqual(submit.call_count, 3)
