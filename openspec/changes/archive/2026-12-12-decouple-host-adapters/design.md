# Design

## Context

参见 `proposal.md`。当前 `mind/domain/`（模型、状态机、事件、过滤链与节律/派发策略）已做到纯 Python 零外部依赖；真正的宿主与个人实例耦合集中在：
1. `src/mind/domain/ports.py` 缺少 `Notifier` 与 `ConversationSource` 端口，且 `AgentRuntime` 与 `MaintenanceService` 带有 OpenClaw 会话/任务前缀假设。
2. `src/mind/application/report_service.py` 反向导入了 `mind.infrastructure.persistence.markdown_bank.atomic_write`。
3. `src/mind/infrastructure/config.py` 使用 `OpenClawSettings` 并默认硬编码个人 ID 与 `~/.openclaw` 路径。
4. `src/mind/bootstrap.py`、`src/mind/cli.py`、`RecentChatSense`、`MarkdownBankProjector`、`OpenClawSessionReader` 直接绑定具体类与人名/渠道。
5. 已入库的 `config/mind.toml`、`config/prompts/*.md`、`README.md`、`pyproject.toml` 混入了个人线上配置与 OpenClaw 专属文案。

同时必须保证线上正在以 60 秒频率运行的 OpenClaw `mind-tick` 任务、`data/mind.db` 与现有记忆归档 **零中断平滑迁移**。

## Goals / Non-Goals

**Goals:**
- 将 Mind 彻底确立为 **宿主无关的通用 AI 自驱力心智引擎**，OpenClaw 仅作为一个可插拔的宿主适配器存在。
- 完善 Hexagonal Architecture 端口契约：`AgentRuntime`、`Notifier`、`ConversationSource`，严格保持 `domain` / `application` 零基础设施依赖。
- 提供开箱即用的内置通用适配器（`noop`、`command`、`stdout`、`none`、`jsonl`），使无任何外部宿主的纯本地测试与自定义宿主接入无需修改核心代码。
- 彻底清除公共仓库与 Python 默认值中的个人 ID、人名、路径与特定渠道字符串；分离跟踪通用模板与 `.gitignore` 本地实例配置。
- 保持 OpenClaw 既有 ACP 命名会话调度与无模型回退行为不变。

**Non-Goals:**
- 不实现模型自动回退机制。
- 不在本变更中重写已推送到远端 Git 的历史提交（如用户后续需要清理旧提交中的 ID，可单独处理）。
- 不重命名或迁移已有的 `data/mind.db` 表结构与历史想法数据。

## Decisions

### 1. 模块目录重组

```text
src/mind/
├── shared/
│   └── fs.py                         # atomic_write 等纯工具，不依赖任何领域/基建
├── domain/
│   ├── ports.py                      # AgentRuntime / Notifier / ConversationSource / Sense / ...
│   └── ...
├── application/                      # 仅依赖 domain 与 shared
├── infrastructure/
│   ├── config.py                     # MindSettings / RuntimeSettings / NotifierSettings / ConversationSettings
│   ├── persistence/
│   │   ├── sqlite_store.py
│   │   └── markdown_bank.py          # 可配置 bank_title / owner_name / archive_prefix
│   ├── senses/
│   │   ├── registry.py
│   │   ├── recent_chat.py            # 仅依赖 ConversationSource 端口
│   │   ├── memory_glimpse.py         # 可配置 memory_dir，无默认 ~/.openclaw
│   │   ├── command_sense.py
│   │   └── bilibili.py               # 仅在配置 call_script 时按需注册
│   └── adapters/
│       ├── registry.py               # AdapterFactory 注册表，支持动态扩展
│       ├── noop.py                   # NoopAgentRuntime / StdoutNotifier / NullConversationSource
│       ├── command.py                # CommandAgentRuntime / CommandNotifier
│       ├── jsonl_conversation.py     # 通用 JSONL 对话文件读取器（宿主无关示例源）
│       └── openclaw/                 # OpenClaw 可选宿主适配器插件
│           ├── __init__.py
│           ├── cli_client.py
│           ├── session_reader.py     # 实现 ConversationSource（owner_name/agent_name 可配置）
│           ├── runtime.py            # 实现 AgentRuntime
│           └── notifier.py           # 实现 Notifier
├── bootstrap.py                      # 根据配置解析 AdapterFactory 并装配容器
└── cli.py
```

**备选方案考量**：曾考虑把 OpenClaw 拆成独立 Python 包（单独 PyPI 发行）；但在单体仓库早期阶段维护双包发布成本过高，按 `infrastructure/adapters/openclaw/` 子包物理隔离，即可在代码依赖与安装体验上达到同样清晰边界，未来有需要也可一行拆包。

### 2. 核心端口接口收口（`src/mind/domain/ports.py`）

- **`DeliveryResult`**（放于 `domain/models.py`）：`ok: bool`、`channel: str`、`message_id: str | None`、`detail: dict`、`error: str`、`dry_run: bool`。
- **`Notifier` Protocol**：
  ```python
  class Notifier(Protocol):
      def send(self, message: str, *, dry_run: bool = False) -> DeliveryResult: ...
  ```
  `cli.py` 的 `mind send` 只调用 `c.notifier.send(msg, dry_run=args.dry_run)`，不再出现 `send_feishu` 或 `openclaw.owner_id`。
- **`ConversationSource` Protocol**：
  ```python
  class ConversationSource(Protocol):
      def get_last_owner_active_ms(self) -> int: ...
      def format_recent_chat(
          self,
          now_ms: int,
          max_interactive: int = 16,
          max_proactive: int = 5,
          max_total_chars: int = 5000,
      ) -> str: ...
  ```
  `RecentChatSense`、`PerceptionService`、`IdeationService`、`DispatchService` 全部通过 `ConversationSource` 获取对话与主人活跃时间。
- **`AgentRuntime` Protocol**：
  ```python
  class AgentRuntime(Protocol):
      def preferred_model(self) -> str | None: ...
      def dispatch_think(self, run_id: str, prompt: str, model: str | None) -> bool: ...
      def dispatch_exec(self, thought_id: str, prompt: str, model: str | None) -> bool: ...
      def dispatch_ask(self, run_id: str, prompt: str, model: str | None) -> bool: ...
      def dispatch_report(self, day: str, prompt: str, model: str | None) -> bool: ...
      def maintenance_cleanup(self, stale_age_ms: int, now_ms: int) -> dict[str, Any]: ...
  ```
  将原先 `main_session_model`、`sync_managed_models`、`cleanup_stale_jobs(prefixes, ...)`、`reset_sessions(session_keys)` 收口：OpenClaw 的 `mind-run-*` 前缀与 `think_session_key` / `ask_session_key` 重置全部封进 `OpenClawAgentRuntime.maintenance_cleanup(...)`，`MaintenanceService` 不再出现任何 OpenClaw 会话名。

### 3. 通用 TOML 配置结构（Breaking Change）

废除顶层 `[openclaw]`，改为纯宿主无关分段（示例为 `config/mind.example.toml`）：

```toml
[mind]
owner_name = "Owner"
agent_name = "Assistant"
owner_id = ""
channel = "direct_message"
timezone_offset_hours = 8
prompts_dir = "config/prompts"        # 相对 MIND_HOME 或绝对路径；本地实例可指向 config/prompts.local
workspace_dir = "."                   # 默认使用 MIND_HOME，绝不默认 ~/.openclaw
bank_path = "data/thought-bank.md"
archive_dir = "data/archive"
bank_title = "Thought Bank"
archive_prefix = "thought-bank-archive"

[runtime]
adapter = "noop"                      # "noop" | "command" | "openclaw" | 自定义注册名
# [runtime.command] ...
# [runtime.openclaw] ...

[notifier]
adapter = "stdout"                    # "stdout" | "command" | "openclaw" | 自定义注册名
# [notifier.command] ...
# [notifier.openclaw] ...

[conversation]
adapter = "none"                      # "none" | "jsonl" | "openclaw" | 自定义注册名
# [conversation.jsonl] path = "data/chat.jsonl"
# [conversation.openclaw] ...
```

**向后兼容决策**：作为新重写的 1.0 清理，不保留 `[openclaw]` 隐式别名与个人默认值兜底，以免隐私默认值残留在代码中；本地线上配置将在实施阶段一次性同步迁移到新格式，并通过 `bin/mind status` / `bin/mind tick` 验证。

### 4. Prompt 模板占位符与本地人设隔离

- 仓库内 `config/prompts/{think,execute,ask,report}.md` 使用标准占位符：
  - `{{OWNER_NAME}}`、`{{AGENT_NAME}}`、`{{OWNER_ID}}`、`{{CHANNEL}}`、`{{BANK_PATH}}`、`{{MIND_BIN}}`，加上各轮次原有上下文占位符（`{{INBOX_PATH}}`、`{{RESULT_PATH}}`、`{{LEDGER_PATH}}`、`{{ITEMS}}` 等）。
- 文案移除 `"飞书 DM"`、`"Leng"`、`"D"`、`"memory/想法银行.md"` 等专属字样，用中性提示词表达自驱力心智工作流。
- Application 层（`IdeationService`、`DispatchService`、`ApprovalService`、`ReportService`）或统一轻量 `PromptRenderer` helper 负责渲染模板变量，避免 4 个服务重复 `.replace(...)` 链路。
- 本地实际 OpenClaw 运行可将原个性化 Prompt 保留在 `.gitignore` 忽略的 `config/prompts.local/*.md`，并通过 `config/mind.toml` 的 `[mind].prompts_dir = "config/prompts.local"` 引用，线上对话语气与人设零回归。

### 5. 适配器工厂注册表（Extensibility）

在 `src/mind/infrastructure/adapters/registry.py` 提供 `AdapterRegistry`（包含 `runtime`、`notifier`、`conversation` 三类工厂字典）：
- 启动时注册内置适配器（`noop`/`command`/`openclaw` 等）；
- 外部或测试可通过自定义 `AdapterRegistry` 注入自定义宿主适配器，无需修改 `bootstrap.py` 核心逻辑。

## Risks / Trade-offs

- **[Risk] 迁移本地 `config/mind.toml` 时若配置项映射错误，可能导致下一次 60 秒 `mind-tick` 失败** → **Mitigation**: 迁移前备份现有本地 `config/mind.toml` 与 `config/prompts/*.md` 到 `config/prompts.local/`；完成代码与新 `config/mind.toml` 后立即执行 `bin/mind status`、`bin/mind send --dry-run`、`bin/mind pulse --force --dry-run`、`bin/mind tick` 全链路冒烟验证。
- **[Risk] `git rm --cached config/mind.toml` 若误用 `git rm` 会删除本地线上配置** → **Mitigation**: 任务中明确使用 `git rm --cached config/mind.toml` 并核对文件仍存在于磁盘且已被 `.gitignore` 忽略。
- **[Risk] 已推送到远端早期 commit（`b9596b5` 等）仍包含旧 `config/mind.toml`** → **Mitigation**: 本设计只保证 `HEAD` 及后续提交彻底干净；已在 Non-Goals 与交付说明中明确告知用户，若需彻底抹除历史提交需另行 `git filter-repo` + force push。

## Migration Plan

1. 在工作区将现有 `config/prompts/*.md` 复制一份到 `config/prompts.local/` 作为本地 OpenClaw 人设模板。
2. 更新 `.gitignore` 加入 `config/mind.toml` 和 `config/prompts.local/`。
3. 完成代码、配置示例（`config/mind.example.toml`、`config/examples/openclaw.toml`）和通用 `config/prompts/*.md` 重构。
4. 按 `config/examples/openclaw.toml` 结构将本地 `config/mind.toml` 更新为新格式（指向 `config/prompts.local/`、保留线上 `owner_id`、`session_db`、`bank_path`、`bili-scroll` 配置）。
5. 执行 `git rm --cached config/mind.toml`（确认磁盘文件保留）。
6. 运行 `python3 -W error -m unittest discover -s tests -v`、本地 `bin/mind` 冒烟命令与 CodeRabbit 本地 CLI 审查。
7. 使用 SSH 远端推送到 `origin main` 后，执行 `openspec archive decouple-host-adapters`（或按用户节奏先推送再归档，任务清单中明确顺序）。
