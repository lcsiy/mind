## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: 限制重复开销
系统 SHALL 在显式启用时跳过短期无新增输入的常规脉冲，保留周期性自由思考，支持直接交付成品与日报草稿。

#### Scenario: 无变化
- **WHEN** 上次成功回收后不满两小时、无新互动或外部材料，方向、记忆和队列不变
- **THEN** 重排下次评估，不增加模型调用次数；强制思考不受此限

#### Scenario: 单次交付
- **WHEN** 直接发送 L0 或回收合规日报
- **THEN** 先持久化占用再交付，失败或无回执不自动重试
