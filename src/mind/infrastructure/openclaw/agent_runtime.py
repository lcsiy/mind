"""AgentRuntime adapter dispatching OpenClaw one-shot agent turns."""
from __future__ import annotations

from mind.infrastructure.openclaw.cli_client import OpenClawCliClient
from mind.infrastructure.openclaw.session_reader import OpenClawSessionReader


class OpenClawAgentRuntime:
    def __init__(
        self,
        cli: OpenClawCliClient,
        sessions: OpenClawSessionReader,
        *,
        think_session_key: str,
        ask_session_key: str,
        job_delay: str = "30s",
        think_timeout_sec: int = 900,
        exec_timeout_sec: int = 600,
        ask_timeout_sec: int = 300,
        report_timeout_sec: int = 600,
    ) -> None:
        self.cli = cli
        self.sessions = sessions
        self.think_session_key = think_session_key
        self.ask_session_key = ask_session_key
        self.job_delay = job_delay
        self.think_timeout_sec = think_timeout_sec
        self.exec_timeout_sec = exec_timeout_sec
        self.ask_timeout_sec = ask_timeout_sec
        self.report_timeout_sec = report_timeout_sec

    def main_session_model(self) -> str | None:
        return self.sessions.get_main_session_model()

    def sync_managed_models(self, model: str) -> bool:
        # One-shot runs pass --model explicitly at dispatch time; nothing permanent to sync.
        return True

    def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool:
        res = self.cli.cron_add(
            name=f"mind-run-think-{run_id}",
            at=self.job_delay,
            session=f"session:{self.think_session_key}",
            message=prompt,
            tools="*",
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

    def cleanup_stale_jobs(
        self, prefixes: tuple[str, ...], max_age_ms: int, now_ms: int
    ) -> list[dict]:
        removed: list[dict] = []
        for job in self.cli.cron_list():
            name = str(job.get("name") or "")
            if not name.startswith(prefixes):
                continue
            created = int(job.get("createdAtMs") or 0)
            enabled = job.get("enabled", True)
            stale = bool(created and now_ms - created > max_age_ms)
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
        return removed

    def reset_sessions(self, session_keys: tuple[str, ...]) -> list[dict]:
        out: list[dict] = []
        for key in session_keys:
            res = self.cli.sessions_delete(key)
            out.append({
                "key": key,
                "ok": res.ok,
                "rc": res.returncode,
            })
        return out
