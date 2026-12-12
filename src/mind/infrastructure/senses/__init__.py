"""Pluggable world perception sense registry and built-in sense adapters."""
from __future__ import annotations

from mind.infrastructure.senses.bilibili import BilibiliSense
from mind.infrastructure.senses.command_sense import CommandSense
from mind.infrastructure.senses.memory_glimpse import MemoryGlimpseSense
from mind.infrastructure.senses.recent_chat import RecentChatSense
from mind.infrastructure.senses.registry import SenseRegistry

__all__ = [
    "BilibiliSense",
    "CommandSense",
    "MemoryGlimpseSense",
    "RecentChatSense",
    "SenseRegistry",
]
