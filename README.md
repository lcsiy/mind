# Mind — 通用 AI 自驱力心智引擎

> **念头廉价，漏斗严苛；轻量感知外部世界，由自己思考并克制行动。**

Mind 是一个**宿主无关（Host-Agnostic）的通用 AI 自驱力心智引擎**。它可以嵌入任意 AI Agent 框架、CLI 工具、自动化网关或独立个人助理中，为其提供持续的自主时间感、轻量世界感知、廉价想法生成、纯规则淘汰漏斗以及受控的执行 / 审批 / 日报闭环。

---

## 一、核心设计理念

1. **想法是廉价的，执行是稀缺的**：每次思考脉冲产生 1–3 个原始念头，大部分在进入执行前就会被红线、语义共振、随机遗忘或 TTL 淘汰；所有念头均在 SQLite 留痕。
2. **轻量世界感知（Perception）**：在触发思考前按概率与冷却抽样「看一眼世界」——既包括内感官（近期对话、近期记忆片段），也包括可插拔外感官（任意轻量 CLI/工具插件）。感知只做浅层取样与超时熔断，绝不演化成重型调研。
3. **单一入口、统一驱动**：任意宿主只需每分钟调用一次 `bin/mind tick`，即可统一完成维护、结果回收、收件箱入库、思考脉冲、执行派发、L2 请示与日报生成。
4. **SQLite 权威账本 + 只读人类视图**：所有状态与向量均存于 `data/mind.db`（WAL 模式），同时自动同步渲染只读 Markdown 视图（`bank_path`），彻底消除并发写与文件膨胀问题。
5. **宿主可插拔（Pluggable Host Adapters）**：核心引擎不绑定任何特定 Agent 运行时或聊天渠道，通过 `AgentRuntime`、`Notifier`、`ConversationSource` 与 `Sense` 四组端口对接不同宿主。

---

## 二、架构与设计模式

采用 **六边形架构（Ports & Adapters）+ 轻量 DDD + 领域事件（Domain Events）**：

```text
                       ┌──────────────────────────┐
                       │  bin/mind (CLI / tick)   │
                       └─────────────┬────────────┘
                                     ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                        Application 应用编排层                             │
│  PerceptionService · IdeationService · DispatchService · ApprovalService │
│  MaintenanceService · ReportService · TickCoordinator · SenseRegistry    │
└───────────────────┬──────────────────────────────────┬───────────────────┘
                    ▼                                  ▼
┌───────────────────────────────────────┐    ┌─────────────────────────────┐
│        Domain 领域核心层（零 I/O）       │    │     Domain EventBus         │
│  • Entity/VO: Thought, Percept, ...   │───▶│  • JsonlAuditLogger         │
│  • StateMachine: 显式状态流转守卫       │    └─────────────────────────────┘
│  • CoR 过滤链: Redline→Gate→Resonance │
│               →Forgetting→Expiry      │
│  • Strategy: Rhythm / Scoring /       │
│              Dispatch                 │
│  • Ports (AgentRuntime / Notifier /   │
│           ConversationSource / Sense) │
└───────────────────┬───────────────────┘
                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                   Infrastructure 基础设施与插件适配层                      │
│  • Persistence : SqliteStore (WAL) + MarkdownBankProjector               │
│  • Host Adapter: AdapterRegistry (noop / command / stdout / jsonl /      │
│                  openclaw / 自定义注册)                                   │
│  • Senses 插件 : RecentChat / MemoryGlimpse / CommandSense / Bilibili    │
│  • Similarity  : OllamaEmbedder (可选，含 difflib 相似度回退)             │
└──────────────────────────────────────────────────────────────────────────┘
```

关键模式：
- **依赖倒置（Ports & Adapters）**：领域层与编排层零基础设施导入，不依赖任何数据库、网络或宿主 CLI，测试可完全用内存 Fake 覆盖。
- **责任链模式（Chain of Responsibility）**：`FilterPipeline` 串联 `RedlineFilter` → `ApprovalGateFilter` → `ResonanceFilter` → `ForgettingFilter`，顺序与开关可调。
- **策略模式（Strategy）**：`ScoringStrategy`、`RhythmPolicy`、`DispatchPolicy` 独立封装，易于按需替换。
- **插件注册表（Registry）**：所有感官实现 `Sense` 协议并注册至 `SenseRegistry`；所有宿主运行时、通知渠道与对话源通过 `AdapterRegistry` 按配置装配。

---

## 三、目录结构

```text
mind/
├── README.md
├── pyproject.toml
├── bin/mind                              # 统一 CLI 入口
├── config/
│   ├── mind.example.toml                 # 通用配置示例（宿主无关独立模式）
│   ├── examples/openclaw.toml            # OpenClaw 宿主集成示例配置
│   └── prompts/                          # 通用占位符版 think / execute / ask / report 模板
├── src/mind/
│   ├── cli.py
│   ├── bootstrap.py                      # 组合根 (Composition Root)
│   ├── shared/                           # 纯文件原子写与单遍模板渲染工具
│   ├── domain/                           # 纯领域模型、状态机、事件、Ports 与策略
│   ├── application/                      # 感知、思考、派发、审批、维护、日报、Tick 编排
│   └── infrastructure/
│       ├── config.py                     # 通用 TOML 配置加载器
│       ├── persistence/                  # SQLite (WAL) 与只读 Markdown 视图
│       ├── senses/                       # 可插拔世界感知插件
│       ├── similarity/                   # 向量相似度引擎
│       └── adapters/                     # 宿主适配器注册表与内置适配器
│           ├── noop.py                   # noop / stdout / none 独立适配器
│           ├── command.py                # 通用子进程 CLI 适配器
│           ├── jsonl_conversation.py     # 通用 JSONL 对话日志读取器
│           └── openclaw/                 # 可选 OpenClaw 宿主适配器
├── tests/                                # 领域、应用、通用适配器与宿主适配器单元测试
├── openspec/                             # 规格与设计变更文档
└── data/                                 # 运行时数据（Git 忽略）
```

> 本地部署建议把实机配置放在已被 `.gitignore` 忽略的 `config/mind.toml`，并将个性化人设 Prompt 放在 `config/prompts.local/` 后通过 `[mind].prompts_dir` 引用，保持公共代码库干净无隐私。

---

## 四、快速开始（宿主无关独立模式）

```bash
# 1. 复制通用示例配置（默认 runtime=noop, notifier=stdout, conversation=none）
cp config/mind.example.toml config/mind.toml

# 2. 查看状态与已注册感官
bin/mind status
bin/mind senses

# 3. 演练一次通知发送与完整 tick（无需外部宿主即可运行）
bin/mind send --message "你好，这是自驱心智的一条测试消息" --dry-run
bin/mind pulse --force --dry-run
bin/mind tick
```

若要对接任意自建 Agent CLI 或消息网关，只需在 `config/mind.toml` 中切换 `[runtime]` / `[notifier]` / `[conversation]` 的 `adapter = "command"` 或 `"jsonl"`（详见 [config/mind.example.toml](config/mind.example.toml)）。

---

## 五、分级与通道规则

| 分级 | 语义 | 处理方式 |
|---|---|---|
| **L0** | 成品话 | 即时通道（10 分钟间隔、主人近期刚活跃则跳过、超过 15 分钟过期不补发），**永不随机遗忘** |
| **L1** | 安全小事 | 45 分钟任务间隔，自动在 workspace 内执行；新产生时按概率（默认 20%）模拟「一闪而过」自然遗忘 |
| **L2** | 需授权决策 | 自动进入 `awaiting`，由 `ask` 轮向用户请示，批准后进执行队列 |
| **L3** | 红线动作 | 涉及资金/删除/改配置/对外发消息，直接丢弃留痕，永不自主执行 |

---

## 六、常用操作

```bash
# 查看整体状态 / 感官插件列表
bin/mind status
bin/mind senses

# 触发一次感知或思考脉冲
bin/mind perceive
bin/mind pulse --force --dry-run
bin/mind pulse --force

# 手动跑一次完整生命周期 tick / 执行维护清理
bin/mind tick
bin/mind cleanup

# 控制开关与关注方向
bin/mind pause
bin/mind resume
bin/mind direction "最近重点关注..."

# 审批与反馈
bin/mind approve <id前缀>
bin/mind drop <id前缀> "原因"
bin/mind feedback <id前缀> up|down
bin/mind set-level <id前缀> L0|L1|L2|L3

# 通过已配置的 Notifier 发送消息 / 生成账本日报 / 归档
bin/mind send --message "你好" --dry-run
bin/mind ledger
bin/mind compact
```

---

## 七、扩展机制

### 1. 扩展新的世界感知（Sense）

**方式 A：零代码配置轻量命令感官**（在 `config/mind.toml` 中追加）：

```toml
[[senses.commands]]
name = "weather"
enabled = true
weight = 0.8
cooldown_min = 180
timeout_sec = 10
max_items = 2
command = ["python3", "/path/to/weather.py"]
format = "lines"
```

**方式 B：编写 Python Sense 插件**：在 `src/mind/infrastructure/senses/` 实现 `Sense` 协议，并在 [bootstrap.py](src/mind/bootstrap.py) 注册即可。

### 2. 扩展新的宿主适配器（Host Adapter）

1. 在 `src/mind/infrastructure/adapters/` 下实现所需的领域端口协议：`AgentRuntime`、`Notifier` 和/或 `ConversationSource`（见 [ports.py](src/mind/domain/ports.py)）。
2. 通过 [registry.py](src/mind/infrastructure/adapters/registry.py) 中的 `AdapterRegistry` 注册自定义适配器名称，无需改动领域层或应用编排层。

---

## 八、宿主集成示例：OpenClaw

OpenClaw 是 Mind 的一个标准可选宿主适配器（位于 [src/mind/infrastructure/adapters/openclaw](src/mind/infrastructure/adapters/openclaw)），不会侵入 Mind 核心逻辑：

1. 复制示例配置：
   ```bash
   cp config/examples/openclaw.toml config/mind.toml
   ```
   填入你的 `[mind].owner_id`、`workspace_dir`、OpenClaw `session_db` 路径与通知渠道（如 `feishu` / `slack` / `telegram`）。
2. 如需保留个性化对话语气，可复制 `config/prompts/` 到 `config/prompts.local/` 并设置 `[mind].prompts_dir = "config/prompts.local"`。
3. 在 OpenClaw 中配置唯一 1 个 60 秒命令定时任务执行：
   ```bash
   /path/to/mind/bin/mind tick
   ```
   `OpenClawAgentRuntime` 会使用独立命名会话（`think_session_key` / `ask_session_key`）与 `--tools "*"` 策略调度后台轮次；`OpenClawNotifier` 通过 `openclaw gateway call send` 经运行中的 Gateway WebSocket RPC 投递通知（避免跨进程直接写 `openclaw-agent.sqlite` 引发会话生命周期冲突）；`OpenClawSessionReader` 只读解码 `event_zstd` 会话记录。

---

## 九、运行测试

```bash
PYTHONPATH=src python3 -W error -m unittest discover -s tests -v
```
