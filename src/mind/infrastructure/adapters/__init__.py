"""Pluggable host adapter registry and built-in host-agnostic adapters."""
from __future__ import annotations

from mind.infrastructure.adapters.command import CommandAgentRuntime, CommandNotifier
from mind.infrastructure.adapters.jsonl_conversation import JsonlConversationSource
from mind.infrastructure.adapters.noop import (
    NoopAgentRuntime,
    NullConversationSource,
    StdoutNotifier,
)
from mind.infrastructure.adapters.registry import AdapterRegistry, default_adapter_registry

__all__ = [
    "AdapterRegistry",
    "CommandAgentRuntime",
    "CommandNotifier",
    "JsonlConversationSource",
    "NoopAgentRuntime",
    "NullConversationSource",
    "StdoutNotifier",
    "default_adapter_registry",
]
