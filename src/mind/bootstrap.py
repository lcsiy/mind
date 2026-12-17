"""Composition root wiring Domain, Application, and Pluggable Infrastructure Adapters."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from dataclasses import dataclass

from mind.application.approval_service import ApprovalService
from mind.application.dispatch_service import DispatchService
from mind.application.exploration_service import ExplorationService
from mind.application.ideation_service import IdeationService
from mind.application.maintenance_service import MaintenanceService
from mind.application.perception_service import PerceptionService
from mind.application.report_service import ReportService
from mind.application.sense_registry import SenseRegistry
from mind.application.tick_coordinator import TickCoordinator
from mind.application.turn_monitor import TurnMonitor
from mind.domain.events import DomainEvent, EmbeddingHealth, EventBus
from mind.domain.models import PromptIdentity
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
from mind.domain.ports import AgentRuntime, ConversationSource, Notifier
from mind.infrastructure.adapters.registry import AdapterRegistry, default_adapter_registry
from mind.infrastructure.senses.video_explorer import BilibiliExplorer
from mind.infrastructure.clock import SystemClock
from mind.infrastructure.config import MindConfig, load_config
from mind.infrastructure.observability.jsonl_logger import JsonlAuditLogger
from mind.infrastructure.persistence.markdown_bank import MarkdownBankProjector
from mind.infrastructure.persistence.sqlite_store import SqlitePerceptAdapter, SqliteStore
from mind.infrastructure.senses import (
    BilibiliSense,
    CommandSense,
    MemoryGlimpseSense,
    RecentChatSense,
)
from mind.infrastructure.similarity.ollama_embedder import OllamaSimilarityEngine


@dataclass
class MindContainer:
    config: MindConfig
    clock: SystemClock
    store: SqliteStore
    events: EventBus
    registry: SenseRegistry
    conversation: ConversationSource
    runtime: AgentRuntime
    notifier: Notifier
    projector: MarkdownBankProjector
    perception: PerceptionService
    ideation: IdeationService
    dispatch: DispatchService
    approval: ApprovalService
    maintenance: MaintenanceService
    report: ReportService
    coordinator: TickCoordinator


def _resolve_sense_path(raw_val: Any, home: Path) -> Path:
    p = Path(str(raw_val)).expanduser()
    return p if p.is_absolute() else (home / p).resolve()


def _build_sense_registry(
    cfg: MindConfig,
    conversation: ConversationSource,
) -> SenseRegistry:
    registry = SenseRegistry()
    raw = cfg.senses_raw
    ttl_h = cfg.perception.percept_ttl_hours
    tz_h = cfg.mind.timezone_offset_hours

    rc_cfg = raw.get("recent_chat", {})
    registry.register(
        RecentChatSense(
            conversation,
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
            cfg.mind.memory_dir,
            enabled=bool(mg_cfg.get("enabled", True)),
            max_chars=int(mg_cfg.get("max_chars", 1500)),
            ttl_hours=ttl_h,
            tz_offset_hours=tz_h,
        )
    )

    bili_cfg = raw.get("bilibili")
    if isinstance(bili_cfg, dict):
        call_script = str(bili_cfg.get("call_script") or "").strip()
        if call_script:
            raw_bili_cfg = str(bili_cfg.get("config_path") or "").strip()
            registry.register(
                BilibiliSense(
                    call_script=_resolve_sense_path(call_script, cfg.home),
                    config_path=_resolve_sense_path(raw_bili_cfg, cfg.home)
                    if raw_bili_cfg
                    else None,
                    keywords=list(bili_cfg.get("keywords", [])),
                    use_mind_interests=bili_cfg.get("use_mind_interests") is True,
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


def build_container(
    config_path: Path | str | None = None,
    *,
    adapters: AdapterRegistry | None = None,
) -> MindContainer:
    cfg = load_config(config_path)
    adapter_reg = adapters or default_adapter_registry()

    clock = SystemClock()
    store = SqliteStore(cfg.db_path)
    percept_repo = SqlitePerceptAdapter(store)
    events = EventBus()
    tz_h = cfg.mind.timezone_offset_hours
    logger = JsonlAuditLogger(cfg.logs_dir, tz_h)
    events.subscribe_all(logger.handle)

    conversation = adapter_reg.create_conversation(cfg)
    runtime = adapter_reg.create_runtime(cfg, conversation)
    notifier = adapter_reg.create_notifier(cfg)

    projector = MarkdownBankProjector(
        bank_path=cfg.mind.bank_path,
        archive_dir=cfg.mind.archive_dir,
        tz_offset=tz_h,
        bank_title=cfg.mind.bank_title,
        owner_name=cfg.mind.owner_name,
        archive_prefix=cfg.mind.archive_prefix,
    )

    # Keep both health projections best-effort, independent of the inbox transaction.
    def save_embedding_health(event: DomainEvent) -> None:
        store.set_json("embedding_health", event.to_dict(), now_ms=event.ts)

    events.subscribe(EmbeddingHealth, save_embedding_health)

    similarity = OllamaSimilarityEngine(
        enabled=cfg.similarity.use_embeddings,
        url=cfg.similarity.ollama_url,
        model=cfg.similarity.model,
        timeout_sec=cfg.similarity.timeout_sec,
        cold_start_timeout_sec=cfg.similarity.cold_start_timeout_sec,
        on_health=lambda status, reason: events.publish(EmbeddingHealth(clock.now_ms(), status, reason)),
    )
    registry = _build_sense_registry(cfg, conversation)

    mind_bin = cfg.home / "bin" / "mind"
    identity = PromptIdentity(
        owner_name=cfg.mind.owner_name,
        agent_name=cfg.mind.agent_name,
        owner_id=cfg.mind.owner_id,
        channel=cfg.mind.channel,
    )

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
            repo=store if cfg.similarity.use_embeddings else None,
        ),
        ForgettingFilter(forget_prob_l1=cfg.filters.forget_prob_l1),
    ], funnel=cfg.filters.funnel)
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
            max_l1_per_day=cfg.dispatch.max_l1_per_day,
            l0_max_age_min=cfg.filters.l0_max_age_min,
            tz_offset_hours=tz_h,
        ),
        scoring=scoring,
        funnel=cfg.filters.funnel,
    )

    perception = PerceptionService(
        clock=clock,
        registry=registry,
        percepts=percept_repo,
        states=store,
        events=events,
        conversation=conversation,
        external_sample_prob=cfg.perception.external_sample_prob,
        max_external_per_pulse=cfg.perception.max_external_per_pulse,
        tz_offset_hours=tz_h,
    )
    bounded = cfg.runtime.adapter == "openclaw" and cfg.runtime.options.get("bounded_turns") is True
    if bounded and (
        cfg.notifier.adapter != "openclaw"
        or not cfg.mind.owner_id
        or cfg.notifier.options.get("target", cfg.mind.owner_id) != cfg.mind.owner_id
        or cfg.notifier.options.get("channel", cfg.mind.channel) != cfg.mind.channel
    ):
        raise ValueError("bounded_turns requires matching owner and OpenClaw notifier")
    bili = registry.get("bilibili")
    share_interests = isinstance(bili, BilibiliSense) and bili.enabled and bili.use_mind_interests
    ideation = IdeationService(
        clock=clock,
        thoughts=store,
        percepts=percept_repo,
        states=store,
        runtime=runtime,
        projector=projector,
        perception=perception,
        conversation=conversation,
        rhythm_policy=rhythm_policy,
        filter_pipeline=filter_pipeline,
        events=events,
        prompt_path=cfg.prompts_dir / "think.md",
        inbox_dir=cfg.inbox_dir,
        bounded=bounded,
        interests_path=cfg.data_dir / "public-interests.json" if share_interests else None,
        ttl_hours=cfg.filters.ttl_hours,
        identity=identity,
        bank_path=cfg.mind.bank_path,
        mind_bin=mind_bin,
        resonance_done_days=cfg.filters.resonance_done_days,
        tz_offset_hours=tz_h,
    )
    dispatch = DispatchService(
        clock=clock,
        thoughts=store,
        states=store,
        runtime=runtime,
        projector=projector,
        conversation=conversation,
        dispatch_policy=dispatch_policy,
        events=events,
        prompt_path=cfg.prompts_dir / "execute.md",
        results_dir=cfg.results_dir,
        mind_bin=mind_bin,
        identity=identity,
        bank_path=cfg.mind.bank_path,
        tz_offset_hours=tz_h,
        record_execution_fn=store.record_execution,
        direct_notifier=notifier if bounded else None,
    )
    approval = ApprovalService(
        clock=clock,
        thoughts=store,
        states=store,
        runtime=runtime,
        projector=projector,
        events=events,
        prompt_path=cfg.prompts_dir / "ask.md",
        mind_bin=mind_bin,
        ttl_hours=cfg.filters.ttl_hours,
        exec_window=dispatch_policy.window,
        identity=identity,
        bank_path=cfg.mind.bank_path,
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
    )
    report = ReportService(
        dispatch_policy=dispatch_policy,
        clock=clock,
        thoughts=store,
        percepts=percept_repo,
        states=store,
        runtime=runtime,
        events=events,
        prompt_path=cfg.prompts_dir / ("report-draft.md" if bounded else "report.md"),
        draft_notifier=notifier if bounded else None,
        reports_dir=cfg.reports_dir,
        bank_path=cfg.mind.bank_path,
        mind_bin=mind_bin,
        identity=identity,
        max_pulses_per_day=cfg.rhythm.max_pulses_per_day,
        recent_dedupe_days=cfg.dispatch.recent_dedupe_days,
        tz_offset_hours=tz_h,
    )
    exploration = None
    if share_interests and bounded and cfg.senses_raw["bilibili"].get("auto_browse") is True:
        from mind.infrastructure.adapters.openclaw.runtime import OpenClawAgentRuntime

        if not isinstance(runtime, OpenClawAgentRuntime) or not isinstance(bili, BilibiliSense):
            raise ValueError("auto_browse requires an isolated review runtime")
        exploration = ExplorationService(
            store, runtime, BilibiliExplorer(bili.call_script.with_name("mind_browse.py")),
            conversation, cfg.results_dir / "reviews", rhythm_policy.window,
            cfg.rhythm.owner_cooldown_min,
        )
    monitor = None
    if cfg.runtime.adapter == "openclaw":
        from mind.infrastructure.adapters.openclaw.runtime import OpenClawAgentRuntime

        if isinstance(runtime, OpenClawAgentRuntime):
            alerts = cfg.runtime.options.get("failure_alerts") is True
            monitor = TurnMonitor(
                store, events, clock, runtime.receipts, cfg.inbox_dir,
                notifier if alerts else None, tz_h,
            )
            runtime.on_submit = monitor.submitted
    coordinator = TickCoordinator(
        monitor=monitor,
        exploration=exploration,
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
        conversation=conversation,
        runtime=runtime,
        notifier=notifier,
        projector=projector,
        perception=perception,
        ideation=ideation,
        dispatch=dispatch,
        approval=approval,
        maintenance=maintenance,
        report=report,
        coordinator=coordinator,
    )
