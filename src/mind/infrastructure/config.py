"""Host-agnostic TOML configuration loader with safe standalone defaults."""
from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mind.domain.models import Level
from mind.domain.policies.funnel import DEFAULT_FUNNEL, FunnelPolicy


@dataclass(frozen=True)
class MindSettings:
    owner_name: str = "Owner"
    agent_name: str = "Assistant"
    owner_id: str = ""
    channel: str = "direct_message"
    timezone_offset_hours: int = 8
    prompts_dir: Path = Path("config/prompts")
    workspace_dir: Path = Path(".")
    memory_dir: Path = Path("memory")
    bank_path: Path = Path("data/thought-bank.md")
    archive_dir: Path = Path("data/archive")
    bank_title: str = "Thought Bank"
    archive_prefix: str = "thought-bank-archive"


@dataclass(frozen=True)
class AdapterSection:
    adapter: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RhythmSettings:
    window_start: str = "09:00"
    window_end: str = "23:00"
    gap_min: int = 30
    gap_jitter_min: int = 10
    trigger_prob: float = 0.70
    owner_cooldown_min: int = 10
    retry_min: int = 5
    max_pulses_per_day: int = 0


@dataclass(frozen=True)
class FilterSettings:
    forget_prob_l1: float = 0.20
    resonance_threshold: float = 0.88
    resonance_done_days: int = 7
    l0_max_age_min: int = 15
    funnel: FunnelPolicy = DEFAULT_FUNNEL
    ttl_hours: dict[Level, int] = field(
        default_factory=lambda: {
            Level.L0: 24,
            Level.L1: 336,
            Level.L2: 720,
            Level.L3: 720,
        }
    )


@dataclass(frozen=True)
class DispatchSettings:
    window_start: str = "09:00"
    window_end: str = "23:30"
    l0_gap_min: int = 10
    l0_owner_cooldown_min: int = 10
    task_gap_min: int = 45
    lease_min: int = 30
    max_attempts: int = 2
    recent_dedupe_days: int = 3
    max_active_pending: int = 200
    max_l1_per_day: int = 4


@dataclass(frozen=True)
class AskSettings:
    batch_size: int = 3
    min_interval_min: int = 10


@dataclass(frozen=True)
class ScheduleSettings:
    compact_time: str = "03:05"
    cleanup_time: str = "03:10"
    ledger_time: str = "21:30"
    report_time: str = "21:35"
    morning_sweep_hours: int = 24
    stale_job_hours: int = 6


@dataclass(frozen=True)
class SimilaritySettings:
    use_embeddings: bool = True
    ollama_url: str = "http://localhost:11434/api/embeddings"
    model: str = "qwen3-embedding:0.6b"
    timeout_sec: float = 2.0
    cold_start_timeout_sec: float = 10.0

    def __post_init__(self) -> None:
        for value in (self.timeout_sec, self.cold_start_timeout_sec):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("similarity timeouts must be finite and positive")


@dataclass(frozen=True)
class PerceptionSettings:
    external_sample_prob: float = 0.50
    max_external_per_pulse: int = 1
    percept_ttl_hours: int = 12


@dataclass(frozen=True)
class MindConfig:
    home: Path
    config_path: Path
    prompts_dir: Path
    data_dir: Path
    db_path: Path
    inbox_dir: Path
    results_dir: Path
    reports_dir: Path
    logs_dir: Path
    lock_path: Path
    mind: MindSettings
    runtime: AdapterSection
    notifier: AdapterSection
    conversation: AdapterSection
    rhythm: RhythmSettings
    filters: FilterSettings
    dispatch: DispatchSettings
    ask: AskSettings
    schedule: ScheduleSettings
    similarity: SimilaritySettings
    perception: PerceptionSettings
    senses_raw: dict[str, Any] = field(default_factory=dict)


def _expand(p: str | Path) -> Path:
    return Path(os.path.expanduser(str(p)))


def _resolve_path(val: str | Path, base: Path) -> Path:
    p = _expand(val)
    return p if p.is_absolute() else (base / p).resolve()


def _parse_adapter_section(section_raw: Any, default_adapter: str) -> AdapterSection:
    if not isinstance(section_raw, dict):
        return AdapterSection(adapter=default_adapter, options={})
    adapter = str(section_raw.get("adapter") or default_adapter).strip() or default_adapter
    options: dict[str, Any] = {}
    for k, v in section_raw.items():
        if k == "adapter" or isinstance(v, dict):
            continue
        options[k] = v
    nested = section_raw.get(adapter)
    if isinstance(nested, dict):
        options.update(nested)
    return AdapterSection(adapter=adapter, options=options)


def default_home() -> Path:
    env = os.environ.get("MIND_HOME")
    if env:
        return _expand(env).resolve()
    # src/mind/infrastructure/config.py -> repo root is 3 parents up
    return Path(__file__).resolve().parents[3]


def _number(value: object, key: str) -> float:
    # TOML booleans coerce to 0/1 in Python. False must never disable a gate.
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{key} must be numeric")
    return float(value)


def _integer(value: object, key: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{key} must be an integer >= {minimum}")
    return value


def load_config(config_path: Path | str | None = None) -> MindConfig:
    home = default_home()
    cfg_file = (
        _resolve_path(config_path, home)
        if config_path is not None
        else _resolve_path(os.environ.get("MIND_CONFIG", home / "config" / "mind.toml"), home)
    )
    raw: dict[str, Any] = {}
    if cfg_file.is_file():
        raw = tomllib.loads(cfg_file.read_text(encoding="utf-8"))

    ms = raw.get("mind", {}) if isinstance(raw.get("mind"), dict) else {}
    data_dir = _resolve_path(ms.get("data_dir", home / "data"), home)
    workspace_dir = _resolve_path(ms.get("workspace_dir", home), home)
    memory_dir = _resolve_path(ms.get("memory_dir", workspace_dir / "memory"), workspace_dir)
    prompts_dir = _resolve_path(ms.get("prompts_dir", home / "config" / "prompts"), home)
    bank_path = _resolve_path(ms.get("bank_path", data_dir / "thought-bank.md"), home)
    archive_dir = _resolve_path(ms.get("archive_dir", data_dir / "archive"), home)

    mind = MindSettings(
        owner_name=str(ms.get("owner_name", MindSettings.owner_name)),
        agent_name=str(ms.get("agent_name", MindSettings.agent_name)),
        owner_id=str(ms.get("owner_id", MindSettings.owner_id)),
        channel=str(ms.get("channel", MindSettings.channel)),
        timezone_offset_hours=int(ms.get("timezone_offset_hours", 8)),
        prompts_dir=prompts_dir,
        workspace_dir=workspace_dir,
        memory_dir=memory_dir,
        bank_path=bank_path,
        archive_dir=archive_dir,
        bank_title=str(ms.get("bank_title", MindSettings.bank_title)),
        archive_prefix=str(ms.get("archive_prefix", MindSettings.archive_prefix)),
    )

    runtime = _parse_adapter_section(raw.get("runtime"), "noop")
    notifier = _parse_adapter_section(raw.get("notifier"), "stdout")
    conversation = _parse_adapter_section(raw.get("conversation"), "none")

    rh = raw.get("rhythm", {})
    rhythm = RhythmSettings(
        window_start=str(rh.get("window_start", "09:00")),
        window_end=str(rh.get("window_end", "23:00")),
        gap_min=int(rh.get("gap_min", 30)),
        gap_jitter_min=int(rh.get("gap_jitter_min", 10)),
        trigger_prob=float(rh.get("trigger_prob", 0.70)),
        owner_cooldown_min=int(rh.get("owner_cooldown_min", 10)),
        retry_min=int(rh.get("retry_min", 5)),
        max_pulses_per_day=int(rh.get("max_pulses_per_day", 0)),
    )

    fl = raw.get("filters", {})
    ttl_raw = fl.get("ttl_hours", {})
    ttl_hours = {
        Level.L0: int(ttl_raw.get("L0", 24)),
        Level.L1: int(ttl_raw.get("L1", 336)),
        Level.L2: int(ttl_raw.get("L2", 720)),
        Level.L3: int(ttl_raw.get("L3", 720)),
    }
    filters = FilterSettings(
        forget_prob_l1=float(fl.get("forget_prob_l1", 0.20)),
        resonance_threshold=float(fl.get("resonance_threshold", 0.88)),
        resonance_done_days=int(fl.get("resonance_done_days", 7)),
        l0_max_age_min=int(fl.get("l0_max_age_min", 15)),
        funnel=FunnelPolicy(
            min_value=_number(fl.get("l1_min_value", 0.5), "l1_min_value"),
            half_life_hours=_number(fl.get("l1_half_life_hours", 6), "l1_half_life_hours"),
            idle_hours=_number(fl.get("l1_idle_hours", 12), "l1_idle_hours"),
            resonance_gap_min=_integer(fl.get("resonance_gap_min", 15), "resonance_gap_min", 1),
        ),
        ttl_hours=ttl_hours,
    )

    dp = raw.get("dispatch", {})
    dispatch = DispatchSettings(
        window_start=str(dp.get("window_start", "09:00")),
        window_end=str(dp.get("window_end", "23:30")),
        l0_gap_min=int(dp.get("l0_gap_min", 10)),
        l0_owner_cooldown_min=int(dp.get("l0_owner_cooldown_min", 10)),
        task_gap_min=int(dp.get("task_gap_min", 45)),
        lease_min=int(dp.get("lease_min", 30)),
        max_attempts=int(dp.get("max_attempts", 2)),
        recent_dedupe_days=int(dp.get("recent_dedupe_days", 3)),
        max_active_pending=int(dp.get("max_active_pending", 200)),
        max_l1_per_day=_integer(dp.get("max_l1_per_day", 4), "max_l1_per_day", 0),
    )

    ak = raw.get("ask", {})
    ask = AskSettings(
        batch_size=int(ak.get("batch_size", 3)),
        min_interval_min=int(ak.get("min_interval_min", 10)),
    )

    sc = raw.get("schedule", {})
    schedule = ScheduleSettings(
        compact_time=str(sc.get("compact_time", "03:05")),
        cleanup_time=str(sc.get("cleanup_time", "03:10")),
        ledger_time=str(sc.get("ledger_time", "21:30")),
        report_time=str(sc.get("report_time", "21:35")),
        morning_sweep_hours=int(sc.get("morning_sweep_hours", 24)),
        stale_job_hours=int(sc.get("stale_job_hours", 6)),
    )

    sm = raw.get("similarity", {})
    similarity = SimilaritySettings(
        use_embeddings=bool(sm.get("use_embeddings", True)),
        ollama_url=str(sm.get("ollama_url", SimilaritySettings.ollama_url)),
        model=str(sm.get("model", SimilaritySettings.model)),
        timeout_sec=_number(sm.get("timeout_sec", 2.0), "timeout_sec"),
        cold_start_timeout_sec=_number(sm.get("cold_start_timeout_sec", 10.0), "cold_start_timeout_sec"),
    )

    pc = raw.get("perception", {})
    perception = PerceptionSettings(
        external_sample_prob=float(pc.get("external_sample_prob", 0.50)),
        max_external_per_pulse=int(pc.get("max_external_per_pulse", 1)),
        percept_ttl_hours=int(pc.get("percept_ttl_hours", 12)),
    )

    return MindConfig(
        home=home,
        config_path=cfg_file,
        prompts_dir=prompts_dir,
        data_dir=data_dir,
        db_path=data_dir / "mind.db",
        inbox_dir=data_dir / "inbox",
        results_dir=data_dir / "results",
        reports_dir=data_dir / "reports",
        logs_dir=data_dir / "logs",
        lock_path=data_dir / "tick.lock",
        mind=mind,
        runtime=runtime,
        notifier=notifier,
        conversation=conversation,
        rhythm=rhythm,
        filters=filters,
        dispatch=dispatch,
        ask=ask,
        schedule=schedule,
        similarity=similarity,
        perception=perception,
        senses_raw=dict(raw.get("senses", {})),
    )
