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
OpenClaw 适配器 SHALL 沿用首选模型且不增加模型回退。所有模型的思考、执行、请示、日报、选片回合 MUST 继承宿主默认工具权限，省略 `--tools`。轻量模式只调整会话与上下文策略。

#### Scenario: Dispatching OpenClaw think and ask turns
- **WHEN** 未开启轻量模式
- **THEN** 思考和请示仍使用各自的命名会话，执行和日报使用隔离会话，均不覆盖工具权限

#### Scenario: Running OpenClaw maintenance cleanup
- **WHEN** 运行宿主维护
- **THEN** 移除过期的一次性作业，重置已配置的命名会话

#### Scenario: Bounded turns
- **WHEN** 任一模型执行轻量思考、日报草稿或视频核验
- **THEN** 使用独立会话和轻量上下文，禁止自动投递，不指定工具列表或备用模型

#### Scenario: Antigravity over ACP
- **WHEN** 主会话模型属于 acp-antigravity 且运行轻量思考、日报或选片
- **THEN** 经宿主 ACP 使用相同的默认工具权限，仍沿用模型、独立会话、轻量上下文和禁止自动投递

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

### Requirement: 异步回合可观测性
系统 SHALL 保存各类回合的提交与终态，MUST NOT 将任务创建成功当作模型执行成功。

#### Scenario: 宿主预检失败
- **WHEN** 已提交任务在宿主预检失败
- **THEN** 记录失败类别并在状态与审计中可见，不因轮询重复计数

#### Scenario: 产物与超时
- **WHEN** 思考回合写入有效的空收件箱，或截至期限仍无任何产物
- **THEN** 前者可成功，后者记为超时，宿主成功但未写文件不直接计为成功

#### Scenario: 连续异常
- **WHEN** 同类回合连续两次失败或超时
- **THEN** 限次发送不含正文或原始错误的提示，暂停时不发送，后续成功重置
