"""Generic subprocess-based AgentRuntime and Notifier adapters (no shell interpolation)."""
from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mind.domain.models import DeliveryResult


def _render_args(command: Sequence[str], mapping: dict[str, str]) -> list[str]:
    rendered: list[str] = []
    for token in command:
        out = str(token)
        for key, val in mapping.items():
            out = out.replace("{" + key + "}", val)
        rendered.append(out)
    return rendered


def _extract_json_dict(stdout: str) -> dict[str, Any] | None:
    text = (stdout or "").strip()
    idx = text.find("{")
    if idx < 0:
        return None
    try:
        parsed = json.loads(text[idx:])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


class CommandAgentRuntime:
    """Executes configured host CLI commands for cognitive turns without shell interpolation."""

    def __init__(
        self,
        *,
        default_cmd: Sequence[str] = (),
        think_cmd: Sequence[str] = (),
        exec_cmd: Sequence[str] = (),
        ask_cmd: Sequence[str] = (),
        report_cmd: Sequence[str] = (),
        cleanup_cmd: Sequence[str] = (),
        model: str | None = None,
        timeout_sec: int = 300,
        cwd: Path | None = None,
    ) -> None:
        self.default_cmd = [str(x) for x in default_cmd if str(x)]
        self.turn_cmds: dict[str, list[str]] = {
            "think": [str(x) for x in think_cmd if str(x)],
            "exec": [str(x) for x in exec_cmd if str(x)],
            "ask": [str(x) for x in ask_cmd if str(x)],
            "report": [str(x) for x in report_cmd if str(x)],
        }
        self.cleanup_cmd = [str(x) for x in cleanup_cmd if str(x)]
        self._model = model
        self.timeout_sec = max(1, int(timeout_sec))
        self.cwd = Path(cwd) if cwd is not None else None

    def preferred_model(self) -> str | None:
        return self._model

    def _dispatch(self, kind: str, turn_id: str, prompt: str, model: str | None) -> bool:
        template_cmd = self.turn_cmds.get(kind) or self.default_cmd
        if not template_cmd:
            return False
        effective_model = model if model is not None else (self._model or "")
        argv = _render_args(
            template_cmd,
            {
                "kind": kind,
                "id": turn_id,
                "model": effective_model,
            },
        )
        env = dict(
            os.environ,
            MIND_TURN_KIND=kind,
            MIND_TURN_ID=turn_id,
            MIND_MODEL=effective_model,
        )
        try:
            proc = subprocess.run(
                argv,
                input=prompt,
                cwd=str(self.cwd) if self.cwd is not None else None,
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool:
        return self._dispatch("think", run_id, prompt, model)

    def dispatch_exec(self, thought_id: str, prompt: str, model: str | None) -> bool:
        return self._dispatch("exec", thought_id, prompt, model)

    def dispatch_ask(self, run_id: str, prompt: str, model: str | None) -> bool:
        return self._dispatch("ask", run_id, prompt, model)

    def dispatch_report(self, day: str, prompt: str, model: str | None) -> bool:
        return self._dispatch("report", day, prompt, model)

    def maintenance_cleanup(self, stale_age_ms: int, now_ms: int) -> dict[str, Any]:
        if not self.cleanup_cmd:
            return {"removed": [], "reset_sessions": []}
        argv = _render_args(
            self.cleanup_cmd,
            {"stale_age_ms": str(stale_age_ms), "now_ms": str(now_ms)},
        )
        env = dict(
            os.environ,
            MIND_STALE_AGE_MS=str(stale_age_ms),
            MIND_NOW_MS=str(now_ms),
        )
        try:
            proc = subprocess.run(
                argv,
                cwd=str(self.cwd) if self.cwd is not None else None,
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "ok": False,
                "removed": [],
                "reset_sessions": [],
                "command_ok": False,
                "error": str(exc),
            }
        parsed = _extract_json_dict(proc.stdout)
        if parsed is not None:
            parsed.setdefault("ok", proc.returncode == 0)
            return parsed
        ok = proc.returncode == 0
        return {
            "ok": ok,
            "removed": [],
            "reset_sessions": [],
            "command_ok": ok,
        }


class CommandNotifier:
    """Delivers outbound messages by invoking a configured command without shell interpolation."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        channel: str = "command",
        owner_id: str = "",
        timeout_sec: int = 30,
        cwd: Path | None = None,
    ) -> None:
        self.command = [str(x) for x in command if str(x)]
        self.channel = channel
        self.owner_id = owner_id
        self.timeout_sec = max(1, int(timeout_sec))
        self.cwd = Path(cwd) if cwd is not None else None

    def send(self, message: str, *, dry_run: bool = False) -> DeliveryResult:
        if not self.command:
            return DeliveryResult(
                ok=False,
                channel=self.channel,
                error="notifier command is not configured",
                dry_run=dry_run,
            )
        argv = _render_args(
            self.command,
            {
                "message": message,
                "owner_id": self.owner_id,
                "channel": self.channel,
            },
        )
        if dry_run:
            return DeliveryResult(
                ok=True,
                channel=self.channel,
                detail={"command": argv, "message": message},
                dry_run=True,
            )

        env = dict(
            os.environ,
            MIND_OWNER_ID=self.owner_id,
            MIND_CHANNEL=self.channel,
        )
        try:
            proc = subprocess.run(
                argv,
                input=message,
                cwd=str(self.cwd) if self.cwd is not None else None,
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return DeliveryResult(
                ok=False,
                channel=self.channel,
                error=str(exc),
                dry_run=False,
            )

        parsed = _extract_json_dict(proc.stdout)
        msg_id = None
        if parsed:
            raw_id = parsed.get("message_id") or parsed.get("messageId")
            msg_id = str(raw_id) if raw_id else None
        return DeliveryResult(
            ok=proc.returncode == 0,
            channel=self.channel,
            message_id=msg_id,
            detail=parsed or ({"stdout": proc.stdout.strip()} if proc.stdout.strip() else {}),
            error=(proc.stderr or "").strip() if proc.returncode != 0 else "",
            dry_run=False,
        )
