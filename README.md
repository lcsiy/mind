# Mind · AI Agent 自驱心智引擎

**念头廉价，执行稀缺。**

Mind 为 AI Agent 提供一套独立于宿主的决策机制。宿主负责运行模型、调用工具和投递消息。Mind 负责决定何时观察、哪些念头值得保留、何时可以行动，以及哪些决定必须交给用户。

例如，Agent 想核查一份上午的采集日志。第一次想到时，Mind 可以暂存它。半小时后，新的线索再次指向同一份日志，这个任务才可能获得执行资格。如果新线索涉及下午的采集，即使两段话几乎一样，Mind 也会分别评估。**队列里有候选、当天还有额度，仍然可以什么都不做。**

[架构总览](#架构总览) · [快速开始](#快速开始) · [运行周期](#运行周期) · [决策漏斗](#决策漏斗) · [宿主协议](#宿主协议) · [接入与扩展](#接入与扩展) · [运行与排障](#运行与排障) · [开发与验证](#开发与验证)

## 架构总览

Mind 采用**六边形架构（Ports and Adapters）**，用领域驱动设计（DDD）组织念头的生命周期和决策规则。CLI 是驱动适配器，应用服务提供用例，领域层定义业务语义与端口，基础设施层提供具体实现。

```text
                    ┌──────────────────────────────────────────┐
                    │       Driving Adapter  驱动适配器        │
                    │      bin/mind tick  →  mind.cli.main     │
                    └────────────────────┬─────────────────────┘
                                         ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  Application  应用编排层                                   Application Services  │
├──────────────────────────────────────────────────────────────────────────────────┤
│  TickCoordinator    PerceptionService    IdeationService     DispatchService     │
│  SenseRegistry      ApprovalService      ReportService       MaintenanceService  │
│  ExplorationService    TurnMonitor                                               │
└────────────────────────┬───────────────────────────────────────────┬─────────────┘
                         ▼                                           ▼
┌──────────────────────────────────────────────────┐    ┌──────────────────────────┐
│  Domain  领域核心                          DDD   │    │  Domain Events  领域事件 │
├──────────────────────────────────────────────────┤    ├──────────────────────────┤
│  Entity         Thought                          │    │  ThoughtIngested         │
│  Value Object   RawThought / ActionScope         │    │  ThoughtAwakened         │
│  State Machine  ThoughtStatus / transition       │    │  ThoughtDispatched       │
│  Filter Chain   FilterPipeline                   │    │  ThoughtCompleted        │
│  Policy         RhythmPolicy / FunnelPolicy      │    │  LeaseExpired            │
│  Strategy       DispatchPolicy / ScoringStrategy │    │  EventBus  同步发布      │
└────────────────────────┬─────────────────────────┘    └────────────┬─────────────┘
                         ▼                                           │
┌────────────────────────────────────────────────────────────┐       │
│  Outbound Ports  出站端口                 typing.Protocol  │       │
├────────────────────────────────────────────────────────────┤       │
│  AgentRuntime / Notifier / ConversationSource / Sense      │       │
│  ThoughtRepository / StateRepository / PerceptRepository   │       │
│  Clock / SimilarityEngine / BankViewProjector              │       │
│  EvidenceReviewer / VideoExplorer                          │       │
└────────────────────────────────────────────────────────────┘       │
                         ▲                                           │
                         │                                           ▼
┌────────────────────────┴─────────────────────────────────────────────────────────┐
│  Infrastructure  基础设施层                                     Driven Adapters  │
├──────────────────────────────────────────────────────────────────────────────────┤
│  Persistence   SqliteStore (WAL) / SqlitePerceptAdapter / MarkdownBankProjector  │
│  Host          AdapterRegistry / CommandAgentRuntime / JsonlConversationSource   │
│  Senses        RecentChatSense, MemoryGlimpseSense, CommandSense, BilibiliSense  │
│  Exploration   BilibiliExplorer                                                  │
│  Similarity    OllamaSimilarityEngine      Audit   JsonlAuditLogger              │
└──────────────────────────────────────────────────────────────────────────────────┘
```

图中向下的箭头表示调用或事件传递，向上的箭头表示适配器实现领域端口。**运行时控制流可以到达数据库和宿主，源码依赖指向领域定义的接口。** [组合根 `build_container()`](src/mind/bootstrap.py) 在进程启动时读取配置、选择适配器、注入策略并注册事件订阅者。

| 设计要素 | 在 Mind 中的职责 | 代码入口 |
|---|---|---|
| 实体与值对象 | `Thought` 以稳定 ID 追踪状态、复现、反馈和执行尝试。`RawThought` 描述输入，`ActionScope` 描述行动范围，`ExecutionResult` 描述一次执行结果 | [领域模型](src/mind/domain/models.py) |
| 应用服务 | `TickCoordinator` 确定用例顺序，服务协调时钟、仓储、模板、文件交换和宿主调用 | [应用层](src/mind/application/) |
| 显式状态机 | `transition()` 校验合法迁移，维护原因、完成时间与租约，拒绝非法跳转 | [状态机](src/mind/domain/state_machine.py) |
| 责任链（Chain of Responsibility） | `FilterPipeline` 按顺序应用入库规则，命中终止条件即停止本条处理 | [过滤链](src/mind/domain/policies/filters.py) |
| 策略（Strategy） | 将思考节律、价值衰减、候选排序和派发限制分开，各自使用同一时钟输入进行测试 | [领域策略](src/mind/domain/policies/) |
| 仓储（Repository）与投影（Projection） | 仓储按领域语义读写念头、感知与调度状态。投影器从账本生成面向用户的 Markdown 视图 | [持久化适配器](src/mind/infrastructure/persistence/) |
| 依赖倒置 | `typing.Protocol` 定义仓储、时钟、感官、相似度、投影和宿主接口。领域规则通过端口访问外部能力 | [端口定义](src/mind/domain/ports.py) |
| 领域事件 | 应用服务发布已发生的事实。进程内 `EventBus` 同步通知订阅者，单个订阅者失败不阻断其他处理 | [事件模型](src/mind/domain/events.py) |

领域层和应用层都不导入 `mind.infrastructure`。替换宿主时，实现相应端口即可。修改“什么值得做”时，优先看领域策略。

## 快速开始

需要 **Python 3.14+**、Bash 和支持 `fcntl.flock` 的系统。运行时只依赖 Python 标准库。源码入口 [bin/mind](bin/mind) 使用 `/usr/bin/python3`，即使激活虚拟环境也不改变这一点。

在仓库根目录运行下面的例子。它使用临时目录、空操作运行时和文字匹配，不读取现有实例的配置与账本，也不会发送消息。为便于复现，例子关闭了随机遗忘。

```bash
(
  set -eu
  demo=$(mktemp -d)
  export MIND_HOME="$demo" MIND_CONFIG="$demo/mind.toml"
  mkdir -p "$demo/config" "$demo/data/inbox"
  cp -R config/prompts "$demo/config/"
  cat > "$MIND_CONFIG" <<'TOML'
[runtime]
adapter = "noop"
[notifier]
adapter = "stdout"
[conversation]
adapter = "none"
[similarity]
use_embeddings = false
[filters]
forget_prob_l1 = 0.0
TOML

  cat > "$demo/data/inbox/demo.json" <<'JSON'
{"thoughts":[
  {"kind":"observation","content":"最近两次采集的记录数有差异"},
  {"level":"L1","content":"核查上午的采集日志，将缺失项写入 gaps.md"}
]}
JSON

  bin/mind tick
  bin/mind status
  id=$(bin/mind status | /usr/bin/python3 -c '
import json, sys
print(json.load(sys.stdin)["funnel"]["candidates"][0]["id"])
')
  bin/mind feedback "$id" up
  bin/mind dispatch --dry-run
  printf '演练目录保留在 %s\n' "$demo"
)
```

第一次查看 `status`，应看到 `funnel.observing = 1`、`held = 1`、`qualified = 0`。投票后，预演中的 `qualified` 变为 1，`l1_used` 仍为 0。如果当前不在执行时窗，预演会同时返回 `outside_exec_window`。这正好说明了**行动资格、派发时机、预算消耗**之间的区别。

`noop` 会接受派发请求，但不会生成念头、执行任务或写回结果。要持续运行，请接入实际宿主，配置一个每 60 秒调用 `bin/mind tick` 的调度任务。

## 运行周期

一次 [tick](src/mind/application/tick_coordinator.py) 在实例文件锁内按以下顺序运行。每个阶段都可独立查看结果。

| 顺序 | 输出字段 | 本轮做什么 |
|---:|---|---|
| 1 | `schedules` | 按本地日期检查归档、宿主清理、晨间清扫、账本和日报 |
| 2 | `reap` | 读取已有结果，处理租约到期、消息失效、休眠到期和硬性期限 |
| 3 | `ingest` | 解析收件箱文件，识别重复、记录观察、筛选或唤起候选 |
| 4 | `pulse` | 判断是否到了思考时机。触发时收集感知，构造提示词并派发思考回合 |
| 5 | `dispatch` | 在合格候选中至多选择一条，执行或直接通知 |
| 6 | `ask` | 在执行时窗内批量请示尚未通知、未经批准的 L2 |
| 7 | `exploration` | 按需探索一项已确认的公开兴趣或回收选片结果 |

新入库的条目有机会在同一轮派发。本轮思考产生的文件则要等下次入库。宿主可以异步执行，Mind 通过文件衔接不同进程的回合。

### 节律与轻量感知

[RhythmPolicy](src/mind/domain/policies/rhythm.py) 默认在 **09:00–23:00** 评估思考。到达下一次计划时间后，触发概率为 70%，用户在最近 10 分钟内活跃也会推迟思考。常规间隔为 30 分钟加 0–10 分钟随机抖动。概率未命中或遇到冷却时重新排期，运行时拒绝思考派发时默认 5 分钟后再试。

[PerceptionService](src/mind/application/perception_service.py) 在思考评估通过节律检查后或手动运行 `perceive` 时采样。

- **内部感知**读取近期对话与记忆片段。思考上下文还包含用户方向、待选任务、近期观察和已完成事项。休眠内容不进入队列摘要。
- **外部感知**默认有 50% 概率启动。`SenseRegistry` 排除禁用、冷却中或权重非正的来源，再按权重无放回抽样，默认每轮最多选一个来源。
- **感知留存**以 `Percept` 表示线索，记录来源、摘要、观察时间和有效期。外部线索默认保留 12 小时。轻量模式仅呈现本轮采样，启用自主兴趣后始终排除旧 B 站缓存。单个感官失败会产生 `sense_failed` 事件。

## 决策漏斗

### 分级与生命周期

| 类型 | 初始处理 | 行动边界 |
|---|---|---|
| 观察 | `observing` | 仅回顾和积累兴趣。不能通过反馈、批准或改级直接变为执行任务 |
| L0 即时消息 | `pending` | 正文是准备发给用户的成品话。默认间隔 10 分钟，用户活跃后冷却 10 分钟，等待超过 15 分钟即失效，不随机遗忘、不自动重试 |
| L1 自主小事 | `pending` 或 `dormant` | 限于可独立完成的安全工作。通过价值门槛后还需满足任务间隔和独立日预算 |
| L2 授权决策 | `awaiting` | 需要用户决定。批准后回到 `pending`，与 L1 共用任务间隔，不占 L1 预算 |
| L3 红线动作 | `dropped` | 入库时直接丢弃并留痕，禁止自主执行 |

分级来自宿主生成的结构化输入。Mind 按声明的等级执行规则，**工具权限、文件访问范围和外发权限仍需由宿主限制**。

下图展示自动调度的主要迁移。一个 L1 在 `pending` 状态下既可能暂存，也可能已经达到行动门槛。资格随时间计算，无须每分钟改写状态。

```text
observing ── 闲置或到期 ──────────────────────────────────▶ expired
dormant   ── 独立复现 ──┐
awaiting  ── 用户批准 ──┴─▶ pending ── 宿主接单 ──▶ executing ── 成功 ──▶ done
                               ▲                       │
                               └───── 允许重试 ────────┘
```

入库时近义改写可直接归入 `duplicate`，红线动作进入 `dropped`。候选、待处理项和休眠项也可能进入 `expired`。正常调度不再派发 `done`、`duplicate`、`dropped` 或 `expired`，归档标志与业务状态分别保存。

### 入库与精准共振

[IdeationService](src/mind/application/ideation_service.py) 先用本地日期与规范化正文生成稳定 ID。正文经过 Unicode NFKC 规范化和空白折叠，观察使用独立的 `obs-` ID 前缀。同日同文重复优先查找原记录或其主项。新 ID 进入[过滤责任链](src/mind/domain/policies/filters.py)。

```text
RedlineFilter  →  ApprovalGateFilter  →  ResonanceFilter  →  ForgettingFilter
   L3 丢弃             L2 待批准              同类去重             L1 随机休眠
```

共振指**同一意图再次出现，给原条目增加一次证据**。近义改写可留下 `duplicate` 记录，通过 `canonical_id` 关联主项。最近 7 天已完成的任务也参与去重，不会因再次出现而自动恢复。

自主 L1 会先用 [ActionScope](src/mind/domain/policies/intent.py) 检查范围，再比较相似度。向量匹配和文字匹配都遵循这些约束。

| 比较情形 | 处理 |
|---|---|
| 日期、时段、具体时间区间、必需文件集合、明确输出或检查与修改动作有冲突 | 跳过该候选，继续寻找其他匹配 |
| 范围兼容，且有相同的非空必需文件集合或具体时点 | 使用 `resonance_threshold`，默认 0.88 |
| 范围兼容，但缺少上述共同依据 | 至少 0.90，配置更高时从其值 |
| 同批重复或距离上次有效出现不足 15 分钟 | 可去重，不增加 L1 行动价值，也不刷新强化时间 |

例如，“核查上午的 `a.csv` 与 `b.csv`”和“核查下午的 `a.csv` 与 `b.csv`”分开处理。仅交换文件顺序不构成冲突。规则识别常见中文时间表达和文件路径，明确为可选的附带输出可排除在比较之外。复杂的多目标工作宜拆成独立条目。

### 遗忘、唤起与价值衰减

新的 L1 通过去重后，默认有 20% 概率进入 `dormant`。抽样以念头 ID 为种子，同一输入可复现。休眠期从创建时算起，默认 12 小时，硬 TTL 更早时以它为准。

- 同一行动在最小间隔后独立复现，可以唤起原条目。它携带一次有效强化回到 `pending`，沿用原 ID、原文和硬期限，后续改写中的额外操作不会自动加入。
- 投票本身不能唤起休眠项。最近一票为 `down`、用户手动丢弃、已过期或已完成的条目不会自动唤起。旧版 `dropped` 记录也不会被重新解释。
- [FunnelPolicy](src/mind/domain/policies/funnel.py) 在派发时计算价值，首次派发默认至少需要 **0.5 分**。最近一票为 `up` 加 2 分，多次投票不叠加。最近一票为 `down` 阻止 L1 派发，包括重试。

```text
行动价值 = (min(有效复现次数, 3) + 正反馈加分) × 2 ^ (−距最近有效信号的小时数 / 半衰期)
```

默认半衰期为 6 小时。假设 09:00 首次想到一件事，09:30 再次独立想到，价值升到 1。如果一直没有派发，15:30 恰好降至 0.5，之后继续暂存。到 21:30 仍无新信号，首次候选因闲置满 12 小时过期。观察也受闲置期限约束。

### 派发与预算

[DispatchPolicy](src/mind/domain/policies/dispatch.py) 默认在 **09:00–23:30** 选择任务。先排除不满足条件的候选，再按 **L0 → 已批准的 L2 → L1** 排序。L1 优先比较行动价值，再用[评分策略](src/mind/domain/policies/scoring.py)比较新鲜度、复现次数、紧急词、感知关联和稳定扰动。紧急措辞和感知编号只能影响排序，不能单独取得行动资格。

L1 与 L2 默认相隔至少 45 分钟。每个本地自然日最多派发 4 次 L1，重试也计入。预演和运行时拒绝不扣额。首次派发还会检查最近 3 天已派发的规范化正文，避免重复执行。额度用完后，候选仍会衰减，次日不会自动补做。

## 宿主协议

[提示模板](config/prompts/)定义四种回合。Mind 单遍替换占位符，宿主负责运行 Agent，并按约定写回文件或发送消息。

| 回合 | 模板 | 协作方式 |
|---|---|---|
| 思考 `think` | [think.md](config/prompts/think.md) | 读取上下文，将 0–3 条念头写入 `{{INBOX_PATH}}`。无新意时写 `{"thoughts":[]}` |
| 执行 `exec` | [execute.md](config/prompts/execute.md) | 按原始范围执行单条念头，将结果写入 `{{RESULT_PATH}}` |
| 请示 `ask` | [ask.md](config/prompts/ask.md) | 向用户说明 `{{ITEMS}}` 中的决策和 ID。默认每批最多 3 条，两次请示至少相隔 10 分钟 |
| 日报 `report` | [report.md](config/prompts/report.md) | 读取 `{{LEDGER_PATH}}` 和 `{{BANK_PATH}}`，结合上下文撰写并投递日报 |

### 收件箱

宿主将 UTF-8 JSON 写入 `data/inbox/<run_id>.json`。推荐使用 `content` 提供正文，兼容字段 `text`。`source` 说明来源，`percept_ids` 可关联感知线索。缺少分级时按观察处理。0–3 条是对思考回合的提示约定，解析器也兼容顶层数组。

```json
{
  "thoughts": [
    {"kind": "observation", "content": "上午的两次采样相差较大"},
    {"level": "L1", "content": "核查上午的采集日志，整理缺失项", "source": "近期记忆", "percept_ids": []}
  ]
}
```

建议宿主先写同目录临时文件，完成后原子重命名到目标路径，避免下一轮读取半份 JSON。解析失败的文件移入 `inbox/failed/`，成功处理的移入 `inbox/processed/`。空内容或无效分级的单条输入可能被跳过。

### 结果与租约

[DispatchService](src/mind/application/dispatch_service.py) 为每次尝试分配独立路径 `results/<id>-a<attempt>.json`，尝试编号从 1 开始。宿主应使用模板提供的完整路径，避免旧结果覆盖新尝试。

```json
{
  "outcome": "done",
  "summary": "已核查上午的采集日志，发现两处缺失",
  "artifacts": ["gaps.md"],
  "message_id": null
}
```

| 结果 | 回收后的状态 |
|---|---|
| `done` | 进入 `done`，记录完成时间 |
| `blocked` | 进入 `awaiting`，清除批准和通知标志。自动请示仅处理 L2，其他分级需人工查看 |
| `failed` 或租约过期 | 默认租约 30 分钟。L0 直接丢弃以防重发，其他任务在尝试次数未满时回到 `pending`，默认最多尝试 2 次 |

L1 重试免首次价值门槛，仍受间隔、负反馈和日预算限制。无法解析的结果不会被当成成功，租约仍会到期。已终结条目的迟到结果不会重新启动任务。

**派发、完成和送达分别核对。** `fire=true` 在非预演时表示已进入派发流程。任务完成要看回收结果的 `outcome`。请示回合被接受后即标记为已通知，实际送达还需核对渠道回执。L0 的执行模板要求只发一次，发送状态不确定时写 `blocked`。

## 接入与扩展

### 配置与实例隔离

[配置加载器](src/mind/infrastructure/config.py) 按 `--config`、`MIND_CONFIG`、`$MIND_HOME/config/mind.toml` 的顺序选择配置。源码运行时 `MIND_HOME` 默认为仓库根。配置文件不存在时会使用默认值，接入前应确认路径正确。

**仅切换 TOML 文件不会自动隔离账本。** 多实例应分别配置 `MIND_HOME` 或 `[mind].data_dir`，并分开工作区和投影路径。相对路径通常以 `MIND_HOME` 为基准，`memory_dir` 相对于 `workspace_dir`。模板中的 `{{MIND_BIN}}` 指向 `$MIND_HOME/bin/mind`，使用自定义实例目录时也要保证宿主能访问该入口。

完整字段见 [mind.example.toml](config/mind.example.toml)。下表列出最常调整的参数。

| 配置段 | 关键默认值 |
|---|---|
| `[mind]` | `timezone_offset_hours = 8`，使用固定 UTC 偏移。时间窗口含开始、不含结束 |
| `[rhythm]` | `gap_min = 30`、`gap_jitter_min = 10`、`trigger_prob = 0.70`、`max_pulses_per_day = 0` |
| `[perception]` | `external_sample_prob = 0.50`、`max_external_per_pulse = 1`、`percept_ttl_hours = 12` |
| `[filters]` | `forget_prob_l1 = 0.20`、`resonance_threshold = 0.88`、`resonance_gap_min = 15`、`resonance_done_days = 7` |
| `[filters]` | `l1_min_value = 0.5`、`l1_half_life_hours = 6`、`l1_idle_hours = 12`、`l0_max_age_min = 15` |
| `[filters.ttl_hours]` | L0 为 24，L1 为 336，L2 和 L3 为 720。短时失效、闲置过期或红线可更早终结条目 |
| `[dispatch]` | `l0_gap_min = 10`、`task_gap_min = 45`、`max_l1_per_day = 4`、`lease_min = 30`、`max_attempts = 2` |

`max_pulses_per_day` 和 `max_l1_per_day` 设为 0 分别取消对应日上限。`l1_min_value = 0` 取消首次派发的分数门槛。共振间隔、半衰期和闲置期限须为正数。

### 可选宿主适配器

三个适配器可独立选择。默认组合为 `noop`、`stdout`、`none`。

| 端口 | 配置段 | 内置实现 |
|---|---|---|
| `AgentRuntime` | `[runtime]` | `noop`、`command`、`openclaw` |
| `Notifier` | `[notifier]` | `stdout`、`command`、`openclaw` |
| `ConversationSource` | `[conversation]` | `none`、`jsonl`、`openclaw` |

- [命令适配器](src/mind/infrastructure/adapters/command.py) 使用参数数组直接启动子进程。运行时从标准输入接收提示词，可通过 `{kind}`、`{id}`、`{model}` 获取回合信息。退出码 0 表示接受请求。通知命令从标准输入接收正文，可在标准输出返回含 `message_id` 的 JSON。
- [JSONL 对话源](src/mind/infrastructure/adapters/jsonl_conversation.py) 每行一条消息，支持毫秒时间戳 `ts`、`role` 和 `content`。角色为 `user`、`assistant` 或 `proactive`。
- 自定义宿主实现所需的 [Protocol](src/mind/domain/ports.py)，通过 [AdapterRegistry](src/mind/infrastructure/adapters/registry.py) 注册工厂。嵌入应用时可向 `build_container(..., adapters=registry)` 注入注册表。

### OpenClaw 接入示例

1. 以 [openclaw.toml](config/examples/openclaw.toml) 为起点配置本地 `config/mind.toml`。已有实例只合并所需字段，避免覆盖原配置。
2. 填写工作区、记忆目录、账本路径、用户 ID 和通知渠道。核对 `session_db`、`main_session_key` 与通知目标 `target` 指向同一用户。为思考和请示分别保留专用会话。
3. 如需定制语气，复制通用模板至 `config/prompts.local/`，设置 `[mind].prompts_dir = "config/prompts.local"`。保留收件箱、结果和账本路径占位符。
4. 在宿主环境检查 `bin/mind status`、`bin/mind senses` 和 `bin/mind pulse --force --dry-run`。确认 Gateway 正在运行、后台账户可访问相关路径后，只配置一个每 60 秒执行仓库内 `bin/mind tick` 绝对路径的周期任务。

[OpenClaw 适配器](src/mind/infrastructure/adapters/openclaw/) 只读解析主会话 SQLite 及压缩事件，读取首选模型。默认思考和请示使用命名会话，执行和日报使用隔离会话，所有一次性任务都继承 OpenClaw 的默认工具权限，并关闭自动投递。

`mind send` 经 `openclaw gateway call send` 走 Gateway RPC，避免独立进程直接写入会话库。`send --dry-run` 只做本地预演。若提示找不到 CLI，检查[启动文件定位逻辑](src/mind/infrastructure/adapters/openclaw/cli_client.py)读取的用户级 systemd 服务和工具安装目录。

### 限制模型开销

[OpenClaw 示例](config/examples/openclaw.toml) 已开启 `[runtime.openclaw].bounded_turns = true`。旧实例需显式开启，并使通知端口的渠道和收件人与 Mind 身份一致。自定义提示词目录须增加 [report-draft.md](config/prompts/report-draft.md)，保留 `{{RESULT_PATH}}` 和 `{{SNAPSHOT}}`。需要宿主支持 `--light-context` 和指定路径写入。关闭轻量上下文后会恢复原始模板和命名会话。

| 阶段 | 限制与交付 |
|---|---|
| 思考 | 每轮独立会话，任务指令仅允许写入指定结果。方向、队列、对话和感知各限 200、800、1400、850 字符。个性语气直接写进模板。没有模型回退 |
| 无新材料 | 上次收件箱已处理、内部上下文指纹未变、本次无新外部线索或错误时，两小时内跳过重复思考，审计原因为 `unchanged`。到期后恢复常规节律判断。强制思考不合并 |
| L0 | 仍由原派发策略决定，先保存执行中状态和唯一一次尝试，再通过通知端口逐字发送，按原结果协议回收。缺少消息 ID 记为阻塞 |
| L1、L2 | 原任务漏斗、执行模板、审批和运行方式保持不变 |
| 日报 | 直接提供至多 1600 字符的统计和摘录，只允许写草稿。后续 tick 通过通知端口发送一次。草稿 20 分钟有效，跨日、暂停、格式异常不投递 |
| 选片 | 独立短会话只接收公开主题、候选 ID、标题和字幕节选，按任务指令写入选片结果。无字幕证据不调模型 |

`status` 提供上次思考提示字符数 `last_prompt_chars`、最近的日报 `report_draft` 和选片 `video_review` 状态。字符数不含宿主引导上下文，不等于账单 Token。投递前先记录尝试，崩溃或无回执时需人工核对，禁止自动重发。

### 宿主工具权限与异步回执

**所有模型统一继承宿主默认工具权限。** 思考、执行、请示、日报和视频核验都省略 `--tools`，工具范围由 OpenClaw 的宿主配置、运行时和会话策略决定。宿主允许写入时，模型可以使用写入工具。切换模型无需修改 Mind 权限配置。

`bounded_turns` 控制上下文和调用开销。轻量回合保留 `--session isolated`、`--light-context` 和 `--no-deliver`。任务指令要求仅写入指定文件，实际文件访问和外发权限仍由宿主执行。外部标题、字幕和感知材料只作为数据处理。

Mind 沿用 OpenClaw 主会话模型。Antigravity 通过宿主 ACP 接入，Mind 无需单独配置模型 API 密钥。轻量回合无法解析主会话模型时记录提交失败，不自动切换模型。

[TurnMonitor](src/mind/application/turn_monitor.py) 按任务 ID 关联 OpenClaw 一次性任务。仅有待核对的宿主任务时，每次 tick 按待确认任务 ID 查询各自最近一条回执。第二次本地核对只检查已回收的产物。记录保存在 SQLite 的 `turn_health` 中，保留最近 64 条终态，审计事件为 `turn_recorded`。升级前的任务不自动回填。

| 查看位置 | 如何判读 |
|---|---|
| `rhythm.fire_count`、`pulse_fired` | 表示思考已提交。运行时仍可能在异步预检中拒绝任务 |
| `status` → `turns.today` | 按本地记录日期统计提交、成功、失败、超时和取消。跨日完成会记在完成日 |
| `turns.pending`、`turns.latest` | 待确认数和每类回合的最近状态。用 `job_id` 在宿主核查，`tool_policy` 表示权限预检失败 |
| `turns.consecutive_failures`、`turns.alerts` | 各类回合的连续失败次数和提示状态。启用 `[runtime.openclaw]` 的 `failure_alerts = true` 时，同类连续两次失败或超时后通过已配置的通知端口提示一次。暂停期间不发，成功后重置。提醒不含提示词和原始错误 |

有效空收件箱也算完成。思考需确认入库，轻量日报需核对投递状态，视频核验允许明确放弃。执行与请示的宿主成功仍须另查业务结果和送达凭据。收到宿主成功回执但没有应有产物时，状态继续等待。通常在计划时间加任务超时和一分钟宽限后结束等待，另受各产物有效期限制。只有本地产物、未获得宿主回执时到期后记为回执超时并以 `artifact_only` 单独标识，不计为成功。系统不会重放失败消息。

### 对话控制技能

根目录的 [SKILL.md](SKILL.md) 是通用控制手册的唯一维护源。用户在聊天里查询状态、解释派发、调整方向或批准任务时，由主会话按手册调用当前实例的 CLI。后台思考、执行、请示和日报继续使用各自的任务书。

在宿主工作区的 `AGENTS.md` 中指定当前实例的 CLI、配置文件与只读账本路径，说明何时使用 `mind-control`。人设和语气留在工作区与本地提示词中。不要把私人身份或实际路径写入通用技能。

**推荐直接加载仓库中的技能。** 在 OpenClaw 配置的 `skills.load.extraDirs` 数组中加入 Mind 仓库根目录的绝对路径，保留其他技能来源。若原来指向同名子目录，直接替换旧项，不要同时保留两个入口。工作区指令按技能名引用 `mind-control`，不要再引用工作区副本。

从副本迁移时，先对比两份 `SKILL.md` 并保留需要的本地改动。配置校验通过后，将工作区的 `skills/mind-control/` 移出技能搜索目录，避免同名副本优先加载。随后核对实际来源。

```bash
openclaw config validate
openclaw skills info mind-control --json
```

确认 `source` 为 `openclaw-extra`、`filePath` 指向仓库根目录的 `SKILL.md`，且 `eligible` 为 `true`。后续只需维护这一份文件。

### 增加感官

在 TOML 中追加以下配置，可以用一条本地命令验证外部感知。`lines` 将非空行转为独立线索，`json` 支持数组或带 `items` 的对象。

```toml
[[senses.commands]]
name = "demo"
command = ["printf", "%s\n", "示例线索"]
format = "lines"
weight = 1.0
cooldown_min = 60
timeout_sec = 5
max_items = 1
```

运行 `bin/mind perceive --sense demo` 可强制采样。需要自定义解析、鉴权或采样逻辑时，在 [senses](src/mind/infrastructure/senses/) 下实现 `Sense`，由组合根注册到 [SenseRegistry](src/mind/application/sense_registry.py)。

### B 站与自主兴趣

按 [示例配置](config/mind.example.toml) 启用 `[senses.bilibili]`，将 `call_script` 指向插件的 `call.py`，开启 `use_mind_interests = true`。插件配置中将 `mindInterests` 指向本实例的 `data/public-interests.json`，设置 `confirmedOnly = true`，升级前没有版本的主题即刻失效。未启用共享兴趣时兼容显式关键词检索。旧字段 `config_path` 只用于读取旧词表。共享模式两条入口均使用插件目录中的 `config.json` 或同一个 `BILI_DUTY_HOME` 目录。

```mermaid
flowchart LR
    T[独立思考] --> I[公开兴趣证据]
    I --> S[SQLite 入库事务]
    S --> P[已确认主题投影]
    P --> B[首页与单主题检索]
    B -->|sense| A[仅当轮观察]
    B -->|browse| M[手动核验]
    P -->|持续想深入探索| E[每日一次主动探索]
    E --> V[视频详情和字幕核验]
    V --> R[隔离选片或放弃]
    R --> D[共享判重和额度]
    M --> D
    D --> F[站内私信]
```

- **形成。** 同一思考 JSON 顶层的 `public_interests` 数组每轮最多取前两个对象。每项包含公开短主题 `topic`、来源 `origin` 和布尔意愿 `explore`。只接受 `origin=self` 且能关联正常派发、半小时内回收的独立回合。外部材料、感知故障、强制回合、重放和旧字符串都不能提供独立证据。兴趣不占念头名额。
- **衰减。** 按忽略空格和大小写的短名称合并。72 小时内至少两次相隔一小时的证据才能确认。内部最多 12 项，每项保留最近 3 次。原子投影最多 6 项，含版本号、公开词、最近证据时间和失效时间。插件独立检查有效期，无有效主题只看登录首页。
- **隐私。** 主题可用于实际平台查询，仅允许 2–20 字的通用概念，禁止人名、内部资料和聊天原句。格式过滤无法判断全部语义。插件不读取 Mind 的对话或数据库。关闭联动时也要断开插件的投影路径。
- **主动探索。** 开启轻量模式和 `[senses.bilibili].auto_browse = true`，插件须提供与 `call.py` 同目录的 `mind_browse.py` 并启用 `autoBrowse`。仅在最近 12 小时的确认回合主动表达探索意愿、未暂停、处于思考时窗且用户冷却结束后启动。每天至多一次，失败或空轮也计入。最多核验两个视频，字幕节选各限 720 字符，允许放弃或选一条。只接受当轮候选，15 分钟内回收。插件统一判重、校验剩余额度并私信指定账户，不使用 L1 预算和通用通知端口。

## 运行与排障

### 账本与一致性

[SqliteStore](src/mind/infrastructure/persistence/sqlite_store.py) 使用 SQLite WAL 保存权威状态。Markdown 是可重建的阅读视图，JSONL 用于审计。手动编辑 Markdown 不会改变调度结果。

| 默认位置 | 用途 |
|---|---|
| `data/mind.db` | `thoughts`、`percepts`、`embeddings`、`executions` 和 `kv_state` |
| `data/inbox/`、`data/results/` | 宿主写入思考产物和各次执行结果 |
| `data/thought-bank.md`、`data/archive/` | 未归档念头视图和按月归档，可通过 `bank_path` 与 `archive_dir` 改址 |
| `data/logs/`、`data/reports/` | 按日记录的事件与 `ledger-YYYY-MM-DD.md` 统计账本 |
| `data/tick.lock` | 串行化 tick 和需要互斥的 CLI 操作。锁等待约 10 秒后超时 |

每个收件箱文件的念头、处理标记和当日统计在同一事务提交，随后移动文件。保留未移走文件和最近 200 个归档文件的名称用于防重。宿主应为每轮生成唯一文件名。

运行时接受执行后，Mind 在同一事务保存执行中状态、尝试次数、租约和日预算。**宿主接单与本地提交之间仍有故障窗口。** 如果进程在此时中断，先核对宿主任务和外发记录，再决定是否重试。

### 常用命令

以下均以 `bin/mind` 为前缀。`ID` 可使用完整 ID 或唯一前缀。指定配置时把全局参数放在子命令前，如 `bin/mind --config config/mind.example.toml status`。

| 操作 | 子命令 |
|---|---|
| 查看与诊断 | `status`、`senses`、`dispatch --dry-run`、`ask --dry-run` |
| 调度与感知 | `tick`、`pulse --force --dry-run`、`perceive --sense demo` |
| 手动处理 | `ingest`、`reap`、`dispatch`、`ask` |
| 用户控制 | `pause`、`resume`、`direction "关注数据质量"`，不带参数的 `direction` 清空方向 |
| 决策与反馈 | `approve ID`、`drop ID "原因"`、`feedback ID up`、`feedback ID down`、`set-level ID L2` |
| 通知与日报 | `send --message "测试" --dry-run`、`send --file note.txt`、`send --stdin`、`ledger`、`report --dry-run` |
| 维护 | `morning-sweep --hours 24 --dry-run`、`compact`、`cleanup` |

`pause` 暂停自动思考、派发、请示和日报投递。维护、回收与入库仍会继续，已交给宿主的任务不会被取消。`pulse --force` 和 `report --force` 可绕过暂停。`--dry-run` 避免对应外部派发，但仍可能初始化数据库、创建目录或补生成当日账本。

### 怎样判断一条念头为什么没执行

1. **查输入。** 查看 `bin/mind status` 返回的 `intake`。当日 `total` 包含重复输入，`duplicate` 记录合并，`forgotten` 记录新进入休眠的数量。`awakened` 是合并中的唤起次数。顶层 `active` 统计未归档条目，包含尚未归档的已完成项。
2. **查资格。** `funnel` 中的 `observing`、`dormant`、`held`、`qualified` 分别表示观察、休眠、暂存 L1 和通过价值筛选的 L1。`candidates` 给出 ID、分数和原因。`l1_low_value` 表示缺少强化，`l1_negative_feedback` 表示负反馈，`l1_stale` 表示闲置到期。
3. **查时机。** `dispatch --dry-run` 给出本轮选择或阻塞原因。`outside_exec_window` 表示不在窗口，`min_gap` 表示任务间隔未满，`l1_budget` 表示额度耗尽。结合 `l1_used`、`l1_limit`、`l1_remaining` 查看预算。
4. **查回执。** 按 ID 在审计日志中核对 `thought_awakened`、`thought_dispatched`、`thought_completed` 和 `lease_expired`。完成事件也会记录失败或阻塞结果，应检查 `outcome`。`tick` 顶层的 `ok` 不能替代各阶段结果。

### 向量服务与降级

默认使用 [OllamaSimilarityEngine](src/mind/infrastructure/similarity/ollama_embedder.py)，向 `http://localhost:11434/api/embeddings` 提交念头正文，以 `qwen3-embedding:0.6b` 生成向量。缓存按念头 ID 和模型名查找。向量可用且维度一致时计算余弦相似度，否则用 `difflib.SequenceMatcher` 比较规范化文本。

每个进程首次请求和熔断恢复探测取 `cold_start_timeout_sec` 与 `timeout_sec` 的较大值，默认 10 秒。加载成功后常规超时为 2 秒。请求失败或向量无效时，同进程 300 秒内不再发起新请求。下一次独立 CLI 调用可重新探测。

`status` 的 `similarity.status` 显示 `unknown`、`ok`、`degraded` 或 `disabled`，查询本身不会探测服务。降级时可查 `embedding_health` 事件及其错误类别。若要求正文不离开进程进行向量计算，设置 `[similarity].use_embeddings = false`。

### 定时维护与升级

| 默认时间 | 动作 |
|---|---|
| 03:05 | `compact` 将超出 200 条容量的低分候选标为过期，归档终态记录并清理旧向量 |
| 03:10 | `cleanup` 委托宿主清理遗留任务和会话，默认过旧任务阈值为 6 小时 |
| 进入思考窗口后 | 晨间清扫创建已满 24 小时、未经批准且没有反馈的候选和待处理项 |
| 21:30 / 21:35 | `ledger` 生成统计快照，`report` 派发叙述性日报。晚于快照的变化需重新生成账本才能看到 |

凌晨维护的补跑窗口到思考时窗开始为止。调度按本地日期记录进度，具体逻辑见 [TickCoordinator](src/mind/application/tick_coordinator.py)。宿主清理可能删除任务或重置命名会话，须使用专用会话和任务前缀。

- **隔离私人数据。** `config/mind.toml`、`config/prompts.local/` 和 `data/` 已由 Git 忽略。账本、结果、日志、向量和提示词可能包含私人内容。自定义目录应另行检查权限和忽略规则。
- **升级与回退。** 先停调度并做 SQLite 一致备份。旧账本缺少 L1 独立计数时，当天按已有任务数保守计入，次日重置。回退到不认识 `observing` 或 `dormant` 的版本前，在备份副本验证兼容处理或恢复升级前快照，并核对期间已派发的任务。

## 开发与验证

| 位置 | 修改入口 |
|---|---|
| [cli.py](src/mind/cli.py) · [bootstrap.py](src/mind/bootstrap.py) | 命令解析、实例装配、策略与适配器绑定 |
| [domain](src/mind/domain/) · [application](src/mind/application/) | 领域模型、端口、规则和用例编排 |
| [infrastructure](src/mind/infrastructure/) · [shared](src/mind/shared/) | 宿主接入、感官、持久化、可观测性、单遍模板渲染与原子写入 |
| [tests](tests/) · [openspec](openspec/specs/) | 可执行回归与行为契约。重点参考[决策漏斗](openspec/specs/thought-funnel/spec.md)和[向量服务容错](openspec/specs/embedding-resilience/spec.md) |

在仓库根使用 Python 3.14+。单独运行测试只需标准库。完整检查另需 OpenSpec CLI，以及支持依赖组的 pip。建议在独立虚拟环境中安装开发依赖。

```bash
# 单元及集成测试
PYTHONPATH=src python3 -B -W error -m unittest discover -s tests

# 开发依赖、离线检查与构建
python3 -m pip install --group dev
bin/check.sh
python3 -m pip wheel --no-deps --no-build-isolation --wheel-dir dist .
```

`bin/check.sh` 运行 Bash 语法检查、Ruff、mypy、测试、OpenSpec 严格校验和 Git 差异检查。新增 Python 文件使用 `ruff format` 排版。行为变更遵循 [项目研发约定](AGENTS.md)，先核对规格，使用临时账本、合成输入和模拟宿主复现边界，再更新代码、测试和文档。
