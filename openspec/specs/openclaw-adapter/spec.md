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
The OpenClaw adapter SHALL inherit the preferred model without fallback, preserve named-session and wildcard compatibility, and support opt-in isolated lightweight writing turns.

#### Scenario: Dispatching OpenClaw think and ask turns
- **WHEN** isolation is disabled
- **THEN** think and ask use configured named sessions and wildcard tools, while cleanup removes stale jobs and resets configured sessions

#### Scenario: Running OpenClaw maintenance cleanup
- **WHEN** maintenance runs
- **THEN** stale one-shot jobs are removed and configured named sessions reset

#### Scenario: Bounded turns
- **WHEN** lightweight thinking, report drafting or evidence review is enabled
- **THEN** the relevant turn uses an isolated session with light context, only the write tool, no fallback delivery and no alternate model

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

### Requirement: 限制重复开销
系统 SHALL 在显式启用时跳过短期无新增输入的常规脉冲，保留周期性自由思考，支持直接交付成品与日报草稿。

#### Scenario: 无变化
- **WHEN** 上次成功回收后不满两小时、无新互动或外部材料，方向、记忆和队列不变
- **THEN** 重排下次评估，不增加模型调用次数；强制思考不受此限

#### Scenario: 单次交付
- **WHEN** 直接发送 L0 或回收合规日报
- **THEN** 先持久化占用再交付，失败或无回执不自动重试
