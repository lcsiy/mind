"""Re-export SenseRegistry and SenseOutcome from application layer."""
from __future__ import annotations

from mind.application.sense_registry import SenseOutcome, SenseRegistry

__all__ = ["SenseOutcome", "SenseRegistry"]
