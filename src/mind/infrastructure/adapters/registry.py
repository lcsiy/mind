"""Declarative factory registry for pluggable host adapters."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mind.domain.ports import AgentRuntime, ConversationSource, Notifier
from mind.infrastructure.adapters.command import CommandAgentRuntime, CommandNotifier
from mind.infrastructure.adapters.jsonl_conversation import JsonlConversationSource
from mind.infrastructure.adapters.noop import (
    NoopAgentRuntime,
    NullConversationSource,
    StdoutNotifier,
)

if TYPE_CHECKING:
    from mind.infrastructure.config import MindConfig

RuntimeFactory = Callable[["MindConfig", ConversationSource], AgentRuntime]
NotifierFactory = Callable[["MindConfig"], Notifier]
ConversationFactory = Callable[["MindConfig"], ConversationSource]


def _resolve_opt_path(raw_val: Any, home: Path) -> Path:
    p = Path(str(raw_val)).expanduser()
    return p if p.is_absolute() else (home / p)


class AdapterRegistry:
    """Registry mapping adapter names in config to concrete host factories."""

    def __init__(self) -> None:
        self._runtimes: dict[str, RuntimeFactory] = {}
        self._notifiers: dict[str, NotifierFactory] = {}
        self._conversations: dict[str, ConversationFactory] = {}

    def register_runtime(self, name: str, factory: RuntimeFactory) -> None:
        self._runtimes[name.strip().lower()] = factory

    def register_notifier(self, name: str, factory: NotifierFactory) -> None:
        self._notifiers[name.strip().lower()] = factory

    def register_conversation(self, name: str, factory: ConversationFactory) -> None:
        self._conversations[name.strip().lower()] = factory

    def create_conversation(self, cfg: MindConfig) -> ConversationSource:
        name = cfg.conversation.adapter.strip().lower()
        factory = self._conversations.get(name)
        if factory is None:
            raise ValueError(f"unknown conversation adapter: {cfg.conversation.adapter}")
        return factory(cfg)

    def create_runtime(self, cfg: MindConfig, conversation: ConversationSource) -> AgentRuntime:
        name = cfg.runtime.adapter.strip().lower()
        factory = self._runtimes.get(name)
        if factory is None:
            raise ValueError(f"unknown runtime adapter: {cfg.runtime.adapter}")
        return factory(cfg, conversation)

    def create_notifier(self, cfg: MindConfig) -> Notifier:
        name = cfg.notifier.adapter.strip().lower()
        factory = self._notifiers.get(name)
        if factory is None:
            raise ValueError(f"unknown notifier adapter: {cfg.notifier.adapter}")
        return factory(cfg)


def _build_noop_runtime(cfg: MindConfig, _conv: ConversationSource) -> AgentRuntime:
    model = cfg.runtime.options.get("model")
    return NoopAgentRuntime(model=str(model) if model else None)


def _build_command_runtime(cfg: MindConfig, _conv: ConversationSource) -> AgentRuntime:
    opts = cfg.runtime.options
    cwd_raw = opts.get("cwd")
    return CommandAgentRuntime(
        default_cmd=opts.get("default_cmd") or opts.get("command") or (),
        think_cmd=opts.get("think_cmd") or (),
        exec_cmd=opts.get("exec_cmd") or (),
        ask_cmd=opts.get("ask_cmd") or (),
        report_cmd=opts.get("report_cmd") or (),
        cleanup_cmd=opts.get("cleanup_cmd") or (),
        model=str(opts["model"]) if opts.get("model") else None,
        timeout_sec=int(opts.get("timeout_sec", 300)),
        cwd=_resolve_opt_path(cwd_raw, cfg.home) if cwd_raw else cfg.mind.workspace_dir,
    )


def _build_stdout_notifier(cfg: MindConfig) -> Notifier:
    opts = cfg.notifier.options
    channel = str(opts.get("channel") or "stdout")
    return StdoutNotifier(channel=channel)


def _build_command_notifier(cfg: MindConfig) -> Notifier:
    opts = cfg.notifier.options
    cwd_raw = opts.get("cwd")
    return CommandNotifier(
        command=opts.get("command") or (),
        channel=str(opts.get("channel") or cfg.mind.channel or "command"),
        owner_id=str(opts.get("target") or cfg.mind.owner_id or ""),
        timeout_sec=int(opts.get("timeout_sec", 30)),
        cwd=_resolve_opt_path(cwd_raw, cfg.home) if cwd_raw else cfg.mind.workspace_dir,
    )


def _build_null_conversation(_cfg: MindConfig) -> ConversationSource:
    return NullConversationSource()


def _build_jsonl_conversation(cfg: MindConfig) -> ConversationSource:
    opts = cfg.conversation.options
    raw_path = opts.get("path") or (cfg.data_dir / "chat.jsonl")
    return JsonlConversationSource(
        path=_resolve_opt_path(raw_path, cfg.home),
        owner_name=cfg.mind.owner_name,
        agent_name=cfg.mind.agent_name,
        tz_offset_hours=cfg.mind.timezone_offset_hours,
    )


def _build_openclaw_conversation(cfg: MindConfig) -> ConversationSource:
    from mind.infrastructure.adapters.openclaw.session_reader import OpenClawSessionReader

    opts = cfg.conversation.options
    db_raw = opts.get("session_db") or ""
    return OpenClawSessionReader(
        db_path=_resolve_opt_path(db_raw, cfg.home) if db_raw else "",
        main_session_key=str(opts.get("main_session_key") or ""),
        owner_id=str(opts.get("owner_id") or cfg.mind.owner_id or ""),
        owner_name=cfg.mind.owner_name,
        agent_name=cfg.mind.agent_name,
        tz_offset_hours=cfg.mind.timezone_offset_hours,
    )


def _build_openclaw_runtime(cfg: MindConfig, conversation: ConversationSource) -> AgentRuntime:
    from mind.infrastructure.adapters.openclaw.cli_client import OpenClawCliClient
    from mind.infrastructure.adapters.openclaw.runtime import OpenClawAgentRuntime
    from mind.infrastructure.adapters.openclaw.session_reader import OpenClawSessionReader

    opts = cfg.runtime.options
    cli = OpenClawCliClient()
    sessions = conversation if isinstance(conversation, OpenClawSessionReader) else None
    if sessions is None:
        conv_opts = cfg.conversation.options
        db_raw = opts.get("session_db") or conv_opts.get("session_db") or ""
        main_key = str(
            opts.get("main_session_key") or conv_opts.get("main_session_key") or ""
        )
        owner_id = str(opts.get("owner_id") or conv_opts.get("owner_id") or cfg.mind.owner_id or "")
        sessions = OpenClawSessionReader(
            db_path=_resolve_opt_path(db_raw, cfg.home) if db_raw else "",
            main_session_key=main_key,
            owner_id=owner_id,
            owner_name=cfg.mind.owner_name,
            agent_name=cfg.mind.agent_name,
            tz_offset_hours=cfg.mind.timezone_offset_hours,
        )

    raw_prefixes = opts.get("job_prefixes", ["mind-run-"])
    prefixes = tuple(str(p) for p in raw_prefixes if str(p)) or ("mind-run-",)
    return OpenClawAgentRuntime(
        cli=cli,
        sessions=sessions,
        bounded_turns=opts.get("bounded_turns") is True,
        think_session_key=str(opts.get("think_session_key") or "agent:main:mind-think"),
        ask_session_key=str(opts.get("ask_session_key") or "agent:main:mind-ask"),
        job_delay=str(opts.get("job_delay") or "30s"),
        think_timeout_sec=int(opts.get("think_timeout_sec", 900)),
        exec_timeout_sec=int(opts.get("exec_timeout_sec", 600)),
        ask_timeout_sec=int(opts.get("ask_timeout_sec", 300)),
        report_timeout_sec=int(opts.get("report_timeout_sec", 600)),
        job_prefixes=prefixes,
    )


def _build_openclaw_notifier(cfg: MindConfig) -> Notifier:
    from mind.infrastructure.adapters.openclaw.cli_client import OpenClawCliClient
    from mind.infrastructure.adapters.openclaw.notifier import OpenClawNotifier

    opts = cfg.notifier.options
    cli = OpenClawCliClient()
    channel = str(opts.get("channel") or cfg.mind.channel or "")
    target = str(opts.get("target") or cfg.mind.owner_id or "")
    return OpenClawNotifier(cli=cli, channel=channel, target=target)


def default_adapter_registry() -> AdapterRegistry:
    reg = AdapterRegistry()
    reg.register_runtime("noop", _build_noop_runtime)
    reg.register_runtime("command", _build_command_runtime)
    reg.register_runtime("openclaw", _build_openclaw_runtime)

    reg.register_notifier("stdout", _build_stdout_notifier)
    reg.register_notifier("command", _build_command_notifier)
    reg.register_notifier("openclaw", _build_openclaw_notifier)

    reg.register_conversation("none", _build_null_conversation)
    reg.register_conversation("jsonl", _build_jsonl_conversation)
    reg.register_conversation("openclaw", _build_openclaw_conversation)
    return reg
