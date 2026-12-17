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
- **THEN** the relevant turn uses an isolated session with light context, the write-only tool policy for compatible hosts or the default host policy for acp-antigravity, no fallback delivery and no alternate model

#### Scenario: Antigravity over ACP
- **WHEN** 主会话模型属于 acp-antigravity 且运行轻量思考、日报或选片
- **THEN** 不指定单工具白名单，仍沿用模型、独立会话、轻量上下文和禁止自动投递

## ADDED Requirements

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
