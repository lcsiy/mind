# Proposal

## Why

当前 Mind 仓库在文档、配置、端口定义与依赖装配上存在明显的宿主与个人实例耦合（例如 `README.md` 将其定位为 "OpenClaw 自驱力心智系统"、`config.py` 使用 `OpenClawSettings` 并默认硬编码个人 `owner_id`/路径、`bootstrap.py` 直接绑定 `OpenClaw*` 具体实现、`cli.py` 直接调用 `send_feishu`、Prompts 与账本视图写死特定人名与渠道），这与 Mind 作为**通用 AI 自驱力心智引擎**（OpenClaw 仅是其中一个宿主集成场景）的真实定位相违背，也阻碍后续接入其他 Agent 宿主，并导致个人实例配置误入公共仓库。

## What Changes

- **领域与编排层宿主解耦**：补全宿主无关端口（`AgentRuntime`、`Notifier`、`ConversationSource`），解除 `ReportService` 对基础设施层的反向导入依赖，去除核心服务中对 OpenClaw 会话名/前缀的硬编码。
- **可插拔宿主适配器体系**：引入 `infrastructure/adapters/` 适配器工厂与内置宿主无关适配器（`noop` / `command` Runtime、`stdout` / `command` Notifier、`none` / `jsonl` ConversationSource），并将 OpenClaw 移至 `infrastructure/adapters/openclaw/` 作为可选适配器插件。
- **BREAKING — 通用化配置模型与仓库隐私隔离**：用 `[mind]`、`[runtime]`、`[notifier]`、`[conversation]` 替代顶层 `[openclaw]`；移除 Python 默认值与公共配置中的个人 `owner_id`/路径/人名；将 `config/mind.toml` 与本地人设目录 `config/prompts.local/` 纳入 `.gitignore`（保留当前线上 `mind-tick` 零中断运行），仓库改由 `config/mind.example.toml`、`config/examples/openclaw.toml` 与占位符版 `config/prompts/*.md` 追踪。
- **项目定位与文档重构**：重写 `README.md`、`pyproject.toml` 与 CLI 帮助文案为通用 AI 自驱力心智引擎，将 OpenClaw 作为独立宿主集成示例。

## Capabilities

### New Capabilities
- `host-adapter-ports`: 定义宿主无关的领域端口（`AgentRuntime`、`Notifier`、`ConversationSource`）、可插拔适配器注册/工厂机制，以及领域/应用层零基础设施反向依赖约束。
- `host-agnostic-config`: 定义通用 TOML 配置结构、零个人隐私默认值、占位符 Prompt 模板系统、示例与本地实例配置隔离，以及可选外部感官按需注册规则。
- `openclaw-adapter`: 将 OpenClaw CLI、SQLite 会话读取（含 `event_zstd`）、ACP 命名会话调度与渠道通知封装为标准可插拔宿主适配器。
- `project-positioning`: 重构项目文档、包元数据与 CLI 描述为通用 AI 自驱力心智引擎，并将 OpenClaw 归类为宿主集成示例。

### Modified Capabilities

## Impact

- **受影响模块**：`src/mind/domain/ports.py`、`src/mind/application/{ideation,dispatch,approval,maintenance,report}_service.py`、`src/mind/infrastructure/{config.py,openclaw/*,persistence/markdown_bank.py,senses/*}`、`src/mind/bootstrap.py`、`src/mind/cli.py`、`config/*`、`tests/*`、`.gitignore`、`README.md`、`pyproject.toml`。
- **线上连续性**：本地运行中的 OpenClaw `mind-tick` 任务将迁移至新版局部 `config/mind.toml` 与 `config/prompts.local/`，从 Git 索引移除但保留本地文件，不中断 `data/mind.db` 与现有调度。
- **非目标（Out of Scope）**：不引入任何模型回退机制；本变更不改写已推送到远端的历史 Git 提交。
