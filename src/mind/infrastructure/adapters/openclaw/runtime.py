"""AgentRuntime adapter dispatching OpenClaw one-shot agent turns."""
from __future__ import annotations

from typing import Any

from mind.infrastructure.adapters.openclaw.cli_client import OpenClawCliClient
from mind.infrastructure.adapters.openclaw.session_reader import OpenClawSessionReader


class OpenClawAgentRuntime:
    """Implements AgentRuntime via OpenClaw cron one-shot jobs & ACP named sessions."""

    def __init__(
        self,
        cli: OpenClawCliClient,
        sessions: OpenClawSessionReader,
        *,
        think_session_key: str = "agent:main:mind-think",
        ask_session_key: str = "agent:main:mind-ask",
        bounded_turns: bool = False,
        job_delay: str = "30s",
        think_timeout_sec: int = 900,
        exec_timeout_sec: int = 600,
        ask_timeout_sec: int = 300,
        report_timeout_sec: int = 600,
        job_prefixes: tuple[str, ...] = ("mind-run-",),
    ) -> None:
        self.cli = cli
        self.sessions = sessions
        self.think_session_key = think_session_key
        self.ask_session_key = ask_session_key
        self.bounded_turns = bounded_turns
        self.job_delay = job_delay
        self.think_timeout_sec = think_timeout_sec
        self.exec_timeout_sec = exec_timeout_sec
        self.ask_timeout_sec = ask_timeout_sec
        self.report_timeout_sec = report_timeout_sec
        self.job_prefixes = job_prefixes

    def preferred_model(self) -> str | None:
        return self.sessions.get_main_session_model()

    def _write_turn(self, name: str, prompt: str, model: str | None, timeout: int) -> bool:
        return self.cli.cron_add(
            name=name, at="5s", session="isolated", message=prompt,
            tools="write", light_context=True, model=model, timeout_seconds=timeout,
            no_deliver=True, wake="now", delete_after_run=True,
        ).ok

    def dispatch_review(self, run_id: str, prompt: str, model: str | None) -> bool:
        return self._write_turn(f"mind-run-review-{run_id}", prompt, model, 300)

    def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool:
        res = self.cli.cron_add(
            name=f"mind-run-think-{run_id}",
            at=self.job_delay,
            session="isolated" if self.bounded_turns else f"session:{self.think_session_key}",
            light_context=self.bounded_turns,
            message=prompt,
            tools="write" if self.bounded_turns else "*",
            model=model,
            timeout_seconds=self.think_timeout_sec,
            no_deliver=True,
            wake="now",
            delete_after_run=True,
        )
        return res.ok

    def dispatch_exec(self, thought_id: str, prompt: str, model: str | None) -> bool:
        res = self.cli.cron_add(
            name=f"mind-run-exec-{thought_id}",
            at="5s",
            session="isolated",
            message=prompt,
            tools="*",
            model=model,
            timeout_seconds=self.exec_timeout_sec,
            no_deliver=True,
            wake="now",
            delete_after_run=True,
        )
        return res.ok

    def dispatch_ask(self, run_id: str, prompt: str, model: str | None) -> bool:
        res = self.cli.cron_add(
            name=f"mind-run-ask-{run_id}",
            at=self.job_delay,
            session=f"session:{self.ask_session_key}",
            message=prompt,
            tools="*",
            model=model,
            timeout_seconds=self.ask_timeout_sec,
            no_deliver=True,
            wake="now",
            delete_after_run=True,
        )
        return res.ok

    def dispatch_report(self, day: str, prompt: str, model: str | None) -> bool:
        if self.bounded_turns:
            return self._write_turn(f"mind-run-report-{day}", prompt, model, self.report_timeout_sec)
        res = self.cli.cron_add(
            name=f"mind-run-report-{day}",
            at="5s",
            session="isolated",
            message=prompt,
            tools="*",
            model=model,
            timeout_seconds=self.report_timeout_sec,
            no_deliver=True,
            wake="now",
            delete_after_run=True,
        )
        return res.ok

    def maintenance_cleanup(self, stale_age_ms: int, now_ms: int) -> dict[str, Any]:
        removed: list[dict[str, Any]] = []
        for job in self.cli.cron_list():
            name = str(job.get("name") or "")
            if not name.startswith(self.job_prefixes):
                continue
            created = int(job.get("createdAtMs") or 0)
            enabled = job.get("enabled", True)
            stale = bool(created and now_ms - created > stale_age_ms)
            if (not enabled) or stale:
                jid = str(job.get("id") or "")
                if jid:
                    res = self.cli.cron_rm(jid)
                    removed.append({
                        "id": jid,
                        "name": name,
                        "ok": res.ok,
                        "enabled": enabled,
                        "stale": stale,
                    })

        reset_sessions: list[dict[str, Any]] = []
        for key in (self.think_session_key, self.ask_session_key):
            if not key:
                continue
            res = self.cli.sessions_delete(key)
            reset_sessions.append({
                "key": key,
                "ok": res.ok,
                "rc": res.returncode,
            })

        return {
            "removed": removed,
            "reset_sessions": reset_sessions,
        }
