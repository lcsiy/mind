"""Subprocess wrapper around OpenClaw Node CLI (auto-resolved from systemd/tools)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CliResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    data: dict[str, Any] | None = None


def resolve_openclaw_binary(home: Path | None = None) -> tuple[str, str] | None:
    user_home = home or Path.home()
    unit = user_home / ".config/systemd/user/openclaw-gateway.service"
    node = ""
    entry = ""
    if unit.exists():
        for line in unit.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("ExecStart="):
                parts = line[len("ExecStart="):].strip().split()
                if parts:
                    node = parts[0]
                for part in parts:
                    if part.endswith(("entry.js", "index.js")):
                        entry = part
                        break
                break

    if not (node and Path(node).is_file() and os.access(node, os.X_OK) and entry and Path(entry).is_file()):
        tools_base = user_home / "openclaw/.openclaw/tools"
        if tools_base.is_dir():
            versions = sorted(
                tools_base.glob("node-v*"),
                key=lambda p: [int(x) if x.isdigit() else 0 for x in re.findall(r"\d+", p.name)],
            )
            for cand in reversed(versions):
                cand_node = cand / "bin/node"
                if not (cand_node.is_file() and os.access(cand_node, os.X_OK)):
                    continue
                for cand_entry in (
                    cand / "lib/node_modules/openclaw/dist/index.js",
                    cand / "lib/node_modules/openclaw/dist/entry.js",
                ):
                    if cand_entry.is_file():
                        return str(cand_node), str(cand_entry)
        return None
    return node, entry


def _extract_json(stdout: str) -> dict[str, Any] | None:
    idx = stdout.find("{")
    if idx < 0:
        return None
    try:
        parsed = json.loads(stdout[idx:])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


class OpenClawCliClient:
    """Executes OpenClaw CLI commands cleanly without shell interpolation."""

    def __init__(self, user_home: Path | None = None, timeout_sec: int = 60) -> None:
        self.user_home = user_home or Path.home()
        self.timeout_sec = timeout_sec

    def run(self, *args: str) -> CliResult:
        resolved = resolve_openclaw_binary(self.user_home)
        if not resolved:
            return CliResult(
                ok=False,
                returncode=127,
                stdout="",
                stderr="unable to locate OpenClaw node/entry binary",
                data=None,
            )
        node, entry = resolved
        env = dict(os.environ, HOME=str(self.user_home))
        cwd = self.user_home / ".openclaw"
        try:
            proc = subprocess.run(
                [node, entry, *args],
                cwd=str(cwd if cwd.is_dir() else self.user_home),
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CliResult(ok=False, returncode=-1, stdout="", stderr=str(exc), data=None)
        return CliResult(
            ok=proc.returncode == 0,
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            data=_extract_json(proc.stdout or ""),
        )

    def cron_list(self) -> list[dict[str, Any]]:
        res = self.run("cron", "list", "--all", "--json")
        if not res.ok or not res.data:
            return []
        jobs = res.data.get("jobs") or res.data.get("automations") or []
        return [j for j in jobs if isinstance(j, dict)]

    def cron_add(
        self,
        *,
        name: str,
        at: str,
        session: str,
        message: str,
        tools: str | None = None,
        light_context: bool = False,
        model: str | None = None,
        timeout_seconds: int = 600,
        no_deliver: bool = True,
        wake: str = "now",
        delete_after_run: bool = True,
    ) -> CliResult:
        cmd: list[str] = [
            "cron", "add",
            "--name", name,
            "--at", at,
            "--session", session,
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.extend([
            "--message", message,
            "--wake", wake,
            "--timeout-seconds", str(timeout_seconds),
            "--json",
        ])
        if tools is not None:
            cmd.extend(["--tools", tools])
        if light_context:
            cmd.append("--light-context")
        if no_deliver:
            cmd.append("--no-deliver")
        if delete_after_run:
            cmd.append("--delete-after-run")
        return self.run(*cmd)

    def cron_rm(self, job_id: str) -> CliResult:
        return self.run("cron", "rm", job_id)

    def sessions_delete(self, session_key: str) -> CliResult:
        return self.run("sessions", "delete", session_key, "--yes", "--json")

    def send_message(
        self,
        *,
        channel: str,
        target: str,
        message: str,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> CliResult:
        """Send an outbound channel message via running Gateway WebSocket RPC.

        Using `gateway call send` routes the delivery and session transcript mirroring
        through the single Gateway process instead of opening `openclaw-agent.sqlite`
        out-of-process via `openclaw message send`, preventing SQLite lifecycle conflicts.
        """
        idem_key = (idempotency_key or "").strip() or uuid.uuid4().hex
        if dry_run:
            return CliResult(
                ok=True,
                returncode=0,
                stdout="",
                stderr="",
                data={
                    "action": "send",
                    "via": "gateway-rpc",
                    "dryRun": True,
                    "channel": channel,
                    "to": target,
                    "idempotencyKey": idem_key,
                },
            )
        params = json.dumps(
            {
                "channel": channel,
                "to": target,
                "message": message,
                "idempotencyKey": idem_key,
            },
            ensure_ascii=False,
        )
        return self.run(
            "gateway",
            "call",
            "send",
            "--params",
            params,
            "--timeout",
            "30000",
            "--json",
        )
