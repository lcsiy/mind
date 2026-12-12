# openclaw-adapter Specification

## Purpose

Isolates all OpenClaw-specific integration logic (CLI invocation, SQLite transcript decoding, ACP named-session dispatching, and channel delivery) into an optional adapter package without altering live OpenClaw scheduling semantics.

## Requirements

### Requirement: Isolated OpenClaw adapter package
All OpenClaw-specific implementations SHALL reside under `src/mind/infrastructure/adapters/openclaw/` and SHALL NOT be imported at module top-level by domain, application, or non-OpenClaw adapters.

#### Scenario: Adapter isolation when OpenClaw is disabled
- **WHEN** Mind runs with `runtime.adapter = "noop"`, `notifier.adapter = "stdout"`, and `conversation.adapter = "none"`
- **THEN** OpenClaw adapter classes are not instantiated and OpenClaw binaries or databases are not accessed

### Requirement: OpenClaw runtime adapter behavior preservation
The OpenClaw runtime adapter SHALL implement `AgentRuntime` while preserving ACP named-session routing (`think_session_key`, `ask_session_key`), `--tools "*"` wildcard policy compatibility, model inheritance from main session without model fallback, and cleanup of stale `mind-run-*` jobs and named sessions.

#### Scenario: Dispatching OpenClaw think and ask turns
- **WHEN** the OpenClaw runtime adapter dispatches a `think` or `ask` turn
- **THEN** it schedules a one-shot OpenClaw cron job targeting `session:<think_session_key>` or `session:<ask_session_key>` with `--tools "*"`, explicit model when available, and no model fallback

#### Scenario: Running OpenClaw maintenance cleanup
- **WHEN** `maintenance_cleanup` is invoked on the OpenClaw runtime adapter
- **THEN** stale `mind-run-*` cron jobs older than `stale_job_hours` or disabled are removed and configured named sessions are deleted/reset

### Requirement: OpenClaw channel notifier adapter
The OpenClaw notifier adapter SHALL implement `Notifier` using the configured OpenClaw channel (e.g., `feishu`) and recipient target (`owner_id`) without hardcoding channel names or personal IDs in Python code or CLI parsers.

#### Scenario: Sending notification via OpenClaw CLI
- **WHEN** `mind send` runs with `notifier.adapter = "openclaw"`
- **THEN** the adapter routes delivery through Gateway WebSocket RPC (`openclaw gateway call send`) with configured `channel` and target recipient `to` (avoiding out-of-process SQLite writes) and returns structured `DeliveryResult` with `message_id` when present

### Requirement: OpenClaw conversation source with configurable speaker labels
The OpenClaw conversation source adapter SHALL read OpenClaw SQLite transcripts (including `event_zstd` decompression) and format conversation summaries using configured `owner_name` and `agent_name` instead of hardcoded personal names.

#### Scenario: Formatting transcript with custom display names
- **WHEN** `OpenClawConversationSource` formats recent messages with `owner_name = "Alice"` and `agent_name = "Bot"`
- **THEN** formatted transcript headers and message lines label speakers as `"Alice"` and `"Bot"`
