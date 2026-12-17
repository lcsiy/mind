## MODIFIED Requirements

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
