"""TOML configuration loader with sensible defaults and path derivation."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mind.domain.models import Level


@dataclass(frozen=True)
class OpenClawSettings:
    owner_id: str = "ou_dc0eee3ce13eee71a9cb8534a25d0337"
    main_session_key: str = "agent:main:feishu:direct:ou_dc0eee3ce13eee71a9cb8534a25d0337"
    think_session_key: str = "agent:main:mind-think"
    ask_session_key: str = "agent:main:mind-ask"
    session_db: Path = Path.home() / ".openclaw/agents/main/agent/openclaw-agent.sqlite"
    workspace_dir: Path = Path.home() / ".openclaw/workspace"
    bank_path: Path = Path.home() / ".openclaw/workspace/memory/想法银行.md"
    archive_dir: Path = Path.home() / ".openclaw/workspace/memory"
    think_timeout_sec: int = 900
    exec_timeout_sec: int = 600
    ask_timeout_sec: int = 300
    report_timeout_sec: int = 600
    job_delay: str = "30s"
    timezone_offset_hours: int = 8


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
    openclaw: OpenClawSettings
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


def default_home() -> Path:
    env = os.environ.get("MIND_HOME")
    if env:
        return _expand(env)
    # src/mind/infrastructure/config.py -> repo root is 3 parents up
    return Path(__file__).resolve().parents[3]


def load_config(config_path: Path | str | None = None) -> MindConfig:
    home = default_home()
    cfg_file = (
        _expand(config_path)
        if config_path is not None
        else _expand(os.environ.get("MIND_CONFIG", home / "config" / "mind.toml"))
    )
    raw: dict[str, Any] = {}
    if cfg_file.exists():
        raw = tomllib.loads(cfg_file.read_text(encoding="utf-8"))

    oc = raw.get("openclaw", {})
    openclaw = OpenClawSettings(
        owner_id=str(oc.get("owner_id", OpenClawSettings.owner_id)),
        main_session_key=str(oc.get("main_session_key", OpenClawSettings.main_session_key)),
        think_session_key=str(oc.get("think_session_key", OpenClawSettings.think_session_key)),
        ask_session_key=str(oc.get("ask_session_key", OpenClawSettings.ask_session_key)),
        session_db=_expand(oc.get("session_db", OpenClawSettings.session_db)),
        workspace_dir=_expand(oc.get("workspace_dir", OpenClawSettings.workspace_dir)),
        bank_path=_expand(oc.get("bank_path", OpenClawSettings.bank_path)),
        archive_dir=_expand(oc.get("archive_dir", OpenClawSettings.archive_dir)),
        think_timeout_sec=int(oc.get("think_timeout_sec", 900)),
        exec_timeout_sec=int(oc.get("exec_timeout_sec", 600)),
        ask_timeout_sec=int(oc.get("ask_timeout_sec", 300)),
        report_timeout_sec=int(oc.get("report_timeout_sec", 600)),
        job_delay=str(oc.get("job_delay", "30s")),
        timezone_offset_hours=int(oc.get("timezone_offset_hours", 8)),
    )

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
        timeout_sec=float(sm.get("timeout_sec", 2.0)),
    )

    pc = raw.get("perception", {})
    perception = PerceptionSettings(
        external_sample_prob=float(pc.get("external_sample_prob", 0.50)),
        max_external_per_pulse=int(pc.get("max_external_per_pulse", 1)),
        percept_ttl_hours=int(pc.get("percept_ttl_hours", 12)),
    )

    data_dir = home / "data"
    return MindConfig(
        home=home,
        config_path=cfg_file,
        prompts_dir=home / "config" / "prompts",
        data_dir=data_dir,
        db_path=data_dir / "mind.db",
        inbox_dir=data_dir / "inbox",
        results_dir=data_dir / "results",
        reports_dir=data_dir / "reports",
        logs_dir=data_dir / "logs",
        lock_path=data_dir / "tick.lock",
        openclaw=openclaw,
        rhythm=rhythm,
        filters=filters,
        dispatch=dispatch,
        ask=ask,
        schedule=schedule,
        similarity=similarity,
        perception=perception,
        senses_raw=dict(raw.get("senses", {})),
    )
