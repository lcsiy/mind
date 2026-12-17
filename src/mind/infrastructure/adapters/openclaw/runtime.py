"""AgentRuntime adapter dispatching OpenClaw one-shot agent turns."""

from __future__ import annotations

from typing import Any
from collections.abc import Callable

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
        self.on_submit: Callable[[str, str, str, int, int, bool, bool], None] | None = None

    def preferred_model(self) -> str | None:
        return self.sessions.get_main_session_model()

    def _submit(
        self,
        kind: str,
        key: str,
        prompt: str,
        model: str | None,
        *,
        timeout: int,
        at: str = "5s",
        session: str = "isolated",
        light: bool = False,
    ) -> bool:
        # Do not silently select a host default when a lightweight turn lost its model.
        if light and not model:
            if self.on_submit:
                self.on_submit(kind, key, "", 0, timeout, light, False)
            return False
        # Tool permissions belong to the host, independently of context size and model.
        res = self.cli.cron_add(
            name=f"mind-run-{kind}-{key}",
            at=at,
            session=session,
            message=prompt,
            light_context=light,
            model=model,
            timeout_seconds=timeout,
            no_deliver=True,
            wake="now",
            delete_after_run=True,
        )
        if self.on_submit:
            data = res.data if isinstance(res.data, dict) else {}
            job = data["job"] if isinstance(data.get("job"), dict) else data
            state = job.get("state") or {}
            scheduled = state.get("nextRunAtMs") if isinstance(state, dict) else None
            self.on_submit(
                kind,
                key,
                str(job.get("id") or job.get("jobId") or ""),
                scheduled if isinstance(scheduled, int) else 0,
                timeout,
                light,
                bool(res.ok),
            )
        return res.ok

    def dispatch_review(self, run_id: str, prompt: str, model: str | None) -> bool:
        return self._submit("review", run_id, prompt, model, timeout=300, light=True)

    def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool:
        return self._submit(
            "think",
            run_id,
            prompt,
            model,
            timeout=self.think_timeout_sec,
            at=self.job_delay,
            session="isolated" if self.bounded_turns else f"session:{self.think_session_key}",
            light=self.bounded_turns,
        )

    def dispatch_exec(self, thought_id: str, prompt: str, model: str | None) -> bool:
        return self._submit("exec", thought_id, prompt, model, timeout=self.exec_timeout_sec)

    def dispatch_ask(self, run_id: str, prompt: str, model: str | None) -> bool:
        return self._submit(
            "ask",
            run_id,
            prompt,
            model,
            timeout=self.ask_timeout_sec,
            at=self.job_delay,
            session=f"session:{self.ask_session_key}",
        )

    def dispatch_report(self, day: str, prompt: str, model: str | None) -> bool:
        return self._submit(
            "report", day, prompt, model, timeout=self.report_timeout_sec, light=self.bounded_turns
        )

    def receipts(self, ids: set[str]) -> dict[str, str]:
        """Target individual jobs, including deleted one-shots, even on busy hosts."""
        out: dict[str, str] = {}
        for job_id in sorted(ids):
            res = self.cli.run(
                "cron",
                "runs",
                "--id",
                job_id,
                "--limit",
                "1",
                "--sort",
                "desc",
                "--timeout",
                "5000",
                "--json",
            )
            if not res.ok or not res.data:
                continue
            for entry in res.data.get("entries") or ():
                if not isinstance(entry, dict) or entry.get("jobId") != job_id:
                    continue
                status = entry.get("status")
                if status == "ok":
                    out[job_id] = "ok"
                elif status in ("error", "skipped"):
                    error = str(entry.get("error", "")).casefold()
                    if "cannot enforce" in error and "tool policy" in error:
                        out[job_id] = "tool_policy"
                    elif "timeout" in error or "timed out" in error:
                        out[job_id] = "timeout"
                    else:
                        out[job_id] = "host_error" if status == "error" else "skipped"
                break
        return out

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
                    removed.append(
                        {
                            "id": jid,
                            "name": name,
                            "ok": res.ok,
                            "enabled": enabled,
                            "stale": stale,
                        }
                    )

        reset_sessions: list[dict[str, Any]] = []
        for key in (self.think_session_key, self.ask_session_key):
            if not key:
                continue
            res = self.cli.sessions_delete(key)
            reset_sessions.append(
                {
                    "key": key,
                    "ok": res.ok,
                    "rc": res.returncode,
                }
            )

        return {
            "removed": removed,
            "reset_sessions": reset_sessions,
        }
