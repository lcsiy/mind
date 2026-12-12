"""Composition root wiring Domain, Application, and Infrastructure."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mind.application.approval_service import ApprovalService
from mind.application.dispatch_service import DispatchService
from mind.application.ideation_service import IdeationService
from mind.application.maintenance_service import MaintenanceService
from mind.application.perception_service import PerceptionService
from mind.application.report_service import ReportService
from mind.application.tick_coordinator import TickCoordinator
from mind.domain.events import EventBus
from mind.domain.policies.dispatch import DispatchConfig, DispatchPolicy
from mind.domain.policies.filters import (
    ApprovalGateFilter,
    FilterPipeline,
    ForgettingFilter,
    RedlineFilter,
    ResonanceFilter,
)
from mind.domain.policies.rhythm import RhythmConfig, RhythmPolicy
from mind.domain.policies.scoring import DefaultScoringStrategy
from mind.domain.policies.time_window import TimeWindow
from mind.infrastructure.clock import SystemClock
from mind.infrastructure.config import MindConfig, load_config
from mind.infrastructure.observability.jsonl_logger import JsonlAuditLogger
from mind.infrastructure.openclaw.agent_runtime import OpenClawAgentRuntime
from mind.infrastructure.openclaw.cli_client import OpenClawCliClient
from mind.infrastructure.openclaw.session_reader import OpenClawSessionReader
from mind.infrastructure.persistence.markdown_bank import MarkdownBankProjector
from mind.infrastructure.persistence.sqlite_store import SqlitePerceptAdapter, SqliteStore
from mind.infrastructure.senses import (
    BilibiliSense,
    CommandSense,
    MemoryGlimpseSense,
    RecentChatSense,
    SenseRegistry,
)
from mind.infrastructure.similarity.ollama_embedder import OllamaSimilarityEngine


@dataclass
class MindContainer:
    config: MindConfig
    clock: SystemClock
    store: SqliteStore
    events: EventBus
    registry: SenseRegistry
    cli: OpenClawCliClient
    session_reader: OpenClawSessionReader
    runtime: OpenClawAgentRuntime
    projector: MarkdownBankProjector
    perception: PerceptionService
    ideation: IdeationService
    dispatch: DispatchService
    approval: ApprovalService
    maintenance: MaintenanceService
    report: ReportService
    coordinator: TickCoordinator


def _build_sense_registry(
    cfg: MindConfig,
    session_reader: OpenClawSessionReader,
) -> SenseRegistry:
    registry = SenseRegistry()
    raw = cfg.senses_raw
    ttl_h = cfg.perception.percept_ttl_hours
    tz_h = cfg.openclaw.timezone_offset_hours

    rc_cfg = raw.get("recent_chat", {})
    registry.register(
        RecentChatSense(
            session_reader,
            enabled=bool(rc_cfg.get("enabled", True)),
            max_interactive=int(rc_cfg.get("max_interactive", 16)),
            max_proactive=int(rc_cfg.get("max_proactive", 5)),
            max_chars=int(rc_cfg.get("max_chars", 5000)),
            ttl_hours=ttl_h,
        )
    )

    mg_cfg = raw.get("memory_glimpse", {})
    registry.register(
        MemoryGlimpseSense(
            cfg.openclaw.workspace_dir,
            enabled=bool(mg_cfg.get("enabled", True)),
            max_chars=int(mg_cfg.get("max_chars", 1500)),
            ttl_hours=ttl_h,
            tz_offset_hours=tz_h,
        )
    )

    bili_cfg = raw.get("bilibili", {})
    registry.register(
        BilibiliSense(
            call_script=str(
                bili_cfg.get("call_script", "/home/administrator/.openclaw/bili-scroll/call.py")
            ),
            config_path=bili_cfg.get(
                "config_path", "/home/administrator/.openclaw/bili-scroll/config.json"
            ),
            keywords=list(bili_cfg.get("keywords", [])),
            enabled=bool(bili_cfg.get("enabled", True)),
            weight=float(bili_cfg.get("weight", 1.0)),
            cooldown_min=int(bili_cfg.get("cooldown_min", 90)),
            timeout_sec=int(bili_cfg.get("timeout_sec", 25)),
            max_items=int(bili_cfg.get("max_items", 3)),
            ttl_hours=ttl_h,
        )
    )

    for cmd_cfg in raw.get("commands", []):
        if not isinstance(cmd_cfg, dict):
            continue
        name = str(cmd_cfg.get("name") or "").strip()
        cmd = [str(x) for x in (cmd_cfg.get("command") or []) if str(x)]
        if not name or not cmd:
            continue
        registry.register(
            CommandSense(
                name=name,
                command=cmd,
                enabled=bool(cmd_cfg.get("enabled", True)),
                weight=float(cmd_cfg.get("weight", 1.0)),
                cooldown_min=int(cmd_cfg.get("cooldown_min", 120)),
                timeout_sec=int(cmd_cfg.get("timeout_sec", 15)),
                max_items=int(cmd_cfg.get("max_items", 3)),
                fmt=str(cmd_cfg.get("format", "lines")),
                ttl_hours=ttl_h,
            )
        )

    return registry


def build_container(config_path: Path | str | None = None) -> MindContainer:
    cfg = load_config(config_path)
    clock = SystemClock()
    store = SqliteStore(cfg.db_path)
    percept_repo = SqlitePerceptAdapter(store)
    events = EventBus()
    logger = JsonlAuditLogger(cfg.logs_dir, cfg.openclaw.timezone_offset_hours)
    events.subscribe_all(logger.handle)

    cli = OpenClawCliClient()
    session_reader = OpenClawSessionReader(
        db_path=cfg.openclaw.session_db,
        main_session_key=cfg.openclaw.main_session_key,
        owner_id=cfg.openclaw.owner_id,
        tz_offset_hours=cfg.openclaw.timezone_offset_hours,
    )
    runtime = OpenClawAgentRuntime(
        cli=cli,
        sessions=session_reader,
        think_session_key=cfg.openclaw.think_session_key,
        ask_session_key=cfg.openclaw.ask_session_key,
        job_delay=cfg.openclaw.job_delay,
        think_timeout_sec=cfg.openclaw.think_timeout_sec,
        exec_timeout_sec=cfg.openclaw.exec_timeout_sec,
        ask_timeout_sec=cfg.openclaw.ask_timeout_sec,
        report_timeout_sec=cfg.openclaw.report_timeout_sec,
    )
    projector = MarkdownBankProjector(
        bank_path=cfg.openclaw.bank_path,
        archive_dir=cfg.openclaw.archive_dir,
        tz_offset=cfg.openclaw.timezone_offset_hours,
    )
    similarity = OllamaSimilarityEngine(
        enabled=cfg.similarity.use_embeddings,
        url=cfg.similarity.ollama_url,
        model=cfg.similarity.model,
        timeout_sec=cfg.similarity.timeout_sec,
    )
    registry = _build_sense_registry(cfg, session_reader)

    mind_bin = cfg.home / "bin" / "mind"
    tz_h = cfg.openclaw.timezone_offset_hours

    rhythm_policy = RhythmPolicy(
        RhythmConfig(
            window_start=cfg.rhythm.window_start,
            window_end=cfg.rhythm.window_end,
            gap_min=cfg.rhythm.gap_min,
            gap_jitter_min=cfg.rhythm.gap_jitter_min,
            trigger_prob=cfg.rhythm.trigger_prob,
            owner_cooldown_min=cfg.rhythm.owner_cooldown_min,
            retry_min=cfg.rhythm.retry_min,
            max_pulses_per_day=cfg.rhythm.max_pulses_per_day,
            tz_offset_hours=tz_h,
        )
    )
    filter_pipeline = FilterPipeline([
        RedlineFilter(),
        ApprovalGateFilter(),
        ResonanceFilter(
            similarity=similarity,
            threshold=cfg.filters.resonance_threshold,
            repo=store,
        ),
        ForgettingFilter(forget_prob_l1=cfg.filters.forget_prob_l1),
    ])
    scoring = DefaultScoringStrategy(cfg.filters.ttl_hours)
    dispatch_policy = DispatchPolicy(
        DispatchConfig(
            window_start=cfg.dispatch.window_start,
            window_end=cfg.dispatch.window_end,
            l0_gap_min=cfg.dispatch.l0_gap_min,
            l0_owner_cooldown_min=cfg.dispatch.l0_owner_cooldown_min,
            task_gap_min=cfg.dispatch.task_gap_min,
            lease_min=cfg.dispatch.lease_min,
            max_attempts=cfg.dispatch.max_attempts,
            recent_dedupe_days=cfg.dispatch.recent_dedupe_days,
            max_active_pending=cfg.dispatch.max_active_pending,
            tz_offset_hours=tz_h,
        ),
        scoring=scoring,
    )

    perception = PerceptionService(
        clock=clock,
        registry=registry,
        percepts=percept_repo,
        states=store,
        events=events,
        get_last_owner_active_ms=session_reader.get_last_owner_active_ms,
        external_sample_prob=cfg.perception.external_sample_prob,
        max_external_per_pulse=cfg.perception.max_external_per_pulse,
        tz_offset_hours=tz_h,
    )
    ideation = IdeationService(
        clock=clock,
        thoughts=store,
        percepts=percept_repo,
        states=store,
        runtime=runtime,
        projector=projector,
        perception=perception,
        rhythm_policy=rhythm_policy,
        filter_pipeline=filter_pipeline,
        events=events,
        prompt_path=cfg.prompts_dir / "think.md",
        inbox_dir=cfg.inbox_dir,
        ttl_hours=cfg.filters.ttl_hours,
        resonance_done_days=cfg.filters.resonance_done_days,
        tz_offset_hours=tz_h,
        get_last_owner_active_ms=session_reader.get_last_owner_active_ms,
    )
    dispatch = DispatchService(
        clock=clock,
        thoughts=store,
        states=store,
        runtime=runtime,
        projector=projector,
        dispatch_policy=dispatch_policy,
        events=events,
        prompt_path=cfg.prompts_dir / "execute.md",
        results_dir=cfg.results_dir,
        owner_id=cfg.openclaw.owner_id,
        mind_bin=mind_bin,
        l0_max_age_min=cfg.filters.l0_max_age_min,
        tz_offset_hours=tz_h,
        get_last_owner_active_ms=session_reader.get_last_owner_active_ms,
        record_execution_fn=store.record_execution,
    )
    approval = ApprovalService(
        clock=clock,
        thoughts=store,
        states=store,
        runtime=runtime,
        projector=projector,
        events=events,
        prompt_path=cfg.prompts_dir / "ask.md",
        owner_id=cfg.openclaw.owner_id,
        mind_bin=mind_bin,
        ttl_hours=cfg.filters.ttl_hours,
        exec_window=dispatch_policy.window,
        batch_size=cfg.ask.batch_size,
        min_interval_min=cfg.ask.min_interval_min,
    )
    maintenance = MaintenanceService(
        clock=clock,
        thoughts=store,
        runtime=runtime,
        projector=projector,
        scoring=scoring,
        events=events,
        max_active_pending=cfg.dispatch.max_active_pending,
        resonance_done_days=cfg.filters.resonance_done_days,
        stale_job_hours=cfg.schedule.stale_job_hours,
        job_prefixes=("mind-run-",),
        named_sessions=(cfg.openclaw.think_session_key, cfg.openclaw.ask_session_key),
    )
    report = ReportService(
        clock=clock,
        thoughts=store,
        percepts=percept_repo,
        states=store,
        runtime=runtime,
        events=events,
        prompt_path=cfg.prompts_dir / "report.md",
        reports_dir=cfg.reports_dir,
        bank_path=cfg.openclaw.bank_path,
        owner_id=cfg.openclaw.owner_id,
        mind_bin=mind_bin,
        max_pulses_per_day=cfg.rhythm.max_pulses_per_day,
        recent_dedupe_days=cfg.dispatch.recent_dedupe_days,
        tz_offset_hours=tz_h,
    )
    coordinator = TickCoordinator(
        clock=clock,
        states=store,
        ideation=ideation,
        dispatch=dispatch,
        approval=approval,
        maintenance=maintenance,
        report=report,
        lock_path=cfg.lock_path,
        pulse_window=rhythm_policy.window,
        compact_time=cfg.schedule.compact_time,
        cleanup_time=cfg.schedule.cleanup_time,
        ledger_time=cfg.schedule.ledger_time,
        report_time=cfg.schedule.report_time,
        morning_sweep_hours=cfg.schedule.morning_sweep_hours,
        tz_offset_hours=tz_h,
    )

    return MindContainer(
        config=cfg,
        clock=clock,
        store=store,
        events=events,
        registry=registry,
        cli=cli,
        session_reader=session_reader,
        runtime=runtime,
        projector=projector,
        perception=perception,
        ideation=ideation,
        dispatch=dispatch,
        approval=approval,
        maintenance=maintenance,
        report=report,
        coordinator=coordinator,
    )
