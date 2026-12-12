"""Shared test fakes for Mind unit & integration tests."""
from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher

from mind.domain.models import Percept, SenseContext, SenseKind, make_percept_id, normalize_text
from mind.domain.policies.time_window import make_tz


def ts(hour: int, minute: int = 0, day: int = 12) -> int:
    return int(
        datetime(2026, 12, day, hour, minute, tzinfo=make_tz(8)).timestamp() * 1000
    )


class FakeClock:
    def __init__(self, now: int) -> None:
        self._now = now

    def now_ms(self) -> int:
        return self._now

    def advance(self, delta_ms: int) -> int:
        self._now += delta_ms
        return self._now


class FakeSimilarity:
    def __init__(self, threshold: float = 0.88) -> None:
        self.threshold = threshold

    @property
    def model_name(self) -> str:
        return "fake-sim"

    def embed(self, text: str) -> list[float] | None:
        return None

    def score(
        self,
        text_a: str,
        text_b: str,
        vec_a: list[float] | None = None,
        vec_b: list[float] | None = None,
    ) -> float:
        return SequenceMatcher(None, normalize_text(text_a), normalize_text(text_b)).ratio()


class FakeRuntime:
    def __init__(self, model: str | None = "acp-antigravity/gemini-4-hydrogen") -> None:
        self.model = model
        self.think_calls: list[tuple[str, str, str | None]] = []
        self.exec_calls: list[tuple[str, str, str | None]] = []
        self.ask_calls: list[tuple[str, str, str | None]] = []
        self.report_calls: list[tuple[str, str, str | None]] = []
        self.cleaned: list[tuple[tuple[str, ...], int, int]] = []
        self.reset: list[tuple[str, ...]] = []
        self.fail_next = False

    def main_session_model(self) -> str | None:
        return self.model

    def sync_managed_models(self, model: str) -> bool:
        return True

    def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool:
        if self.fail_next:
            self.fail_next = False
            return False
        self.think_calls.append((run_id, prompt, model))
        return True

    def dispatch_exec(self, thought_id: str, prompt: str, model: str | None) -> bool:
        if self.fail_next:
            self.fail_next = False
            return False
        self.exec_calls.append((thought_id, prompt, model))
        return True

    def dispatch_ask(self, run_id: str, prompt: str, model: str | None) -> bool:
        if self.fail_next:
            self.fail_next = False
            return False
        self.ask_calls.append((run_id, prompt, model))
        return True

    def dispatch_report(self, day: str, prompt: str, model: str | None) -> bool:
        if self.fail_next:
            self.fail_next = False
            return False
        self.report_calls.append((day, prompt, model))
        return True

    def cleanup_stale_jobs(
        self, prefixes: tuple[str, ...], max_age_ms: int, now_ms: int
    ) -> list[dict]:
        self.cleaned.append((prefixes, max_age_ms, now_ms))
        return [{"id": "old-job-1", "name": "mind-run-think-1", "ok": True}]

    def reset_sessions(self, session_keys: tuple[str, ...]) -> list[dict]:
        self.reset.append(session_keys)
        return [{"key": k, "ok": True, "rc": 0} for k in session_keys]


class FakeSense:
    def __init__(
        self,
        name: str,
        kind: SenseKind,
        summary: str = "sample percept",
        *,
        enabled: bool = True,
        weight: float = 1.0,
        cooldown_min: int = 0,
        raise_err: str | None = None,
    ) -> None:
        self._name = name
        self._kind = kind
        self._summary = summary
        self._enabled = enabled
        self._weight = weight
        self._cooldown_ms = cooldown_min * 60_000
        self._raise_err = raise_err
        self.calls = 0

    @property
    def name(self) -> str:
        return self._name

    @property
    def kind(self) -> SenseKind:
        return self._kind

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def weight(self) -> float:
        return self._weight

    @property
    def cooldown_ms(self) -> int:
        return self._cooldown_ms

    def perceive(self, ctx: SenseContext) -> list[Percept]:
        self.calls += 1
        if self._raise_err:
            raise RuntimeError(self._raise_err)
        return [
            Percept(
                id=make_percept_id(self._name, self._summary, ctx.now_ms),
                sense=self._name,
                kind=self._kind,
                summary=self._summary,
                observed_at=ctx.now_ms,
                expires_at=ctx.now_ms + 3_600_000,
                tags=(self._name,),
            )
        ]
