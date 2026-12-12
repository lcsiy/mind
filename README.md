# Mind — OpenClaw 自驱力心智系统

> **念头廉价，漏斗严苛；轻量感知外部世界，由自己思考并克制行动。**

Mind 为 OpenClaw Agent（D）提供持续的自主时间感、轻量世界感知、廉价想法生成、纯规则淘汰漏斗以及受控的执行/请示闭环。

---

## 一、核心设计理念

1. **想法是廉价的，执行是稀缺的**：每次思考脉冲产生 1–3 个原始念头，大部分在进入执行前就会被红线、语义共振、随机遗忘或 TTL 淘汰；所有念头均在 SQLite 留痕。
2. **轻量世界感知（Perception）**：在触发思考前按概率与冷却抽样「看一眼世界」——既包括内感官（近期主会话原话、今日记忆片段），也包括可插拔外感官（例如 B 站轻量检索与未来任意工具/插件）。感知只做浅层取样与超时熔断，绝不演化成重型调研。
3. **单一入口、统一驱动**：OpenClaw 仅保留 1 个 60 秒 `mind-tick` 命令任务，统一完成维护、结果回收、收件箱入库、思考脉冲、执行派发、L2 请示与日报生成。
4. **SQLite 权威账本 + 只读人类视图**：所有状态与向量均存于 `data/mind.db`（WAL 模式），`workspace/memory/想法银行.md` 由系统自动同步渲染为人类可阅读视图，彻底消除并发写与文件膨胀问题。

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
│  MaintenanceService · ReportService · TickCoordinator                    │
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
│  • Ports (Protocol 接口)               │
└───────────────────┬───────────────────┘
                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                   Infrastructure 基础设施与插件适配层                      │
│  • Persistence : SqliteStore (WAL) + MarkdownBankProjector               │
│  • Senses 插件 : SenseRegistry (RecentChat / MemoryGlimpse / Bilibili    │
│                  / CommandSense)                                         │
│  • OpenClaw    : CliClient / SessionReader (支持 event_zstd) / Runtime    │
│  • Similarity  : OllamaEmbedder (qwen3-embedding:0.6b + difflib 回退)    │
└──────────────────────────────────────────────────────────────────────────┘
```

关键模式：
- **依赖倒置（Ports & Adapters）**：领域层不依赖任何数据库、网络或 OpenClaw CLI，测试可完全用内存 Fake 覆盖。
- **责任链模式（Chain of Responsibility）**：`FilterPipeline` 串联 `RedlineFilter` → `ApprovalGateFilter` → `ResonanceFilter` → `ForgettingFilter`，顺序与开关完全可插拔。
- **策略模式（Strategy）**：`ScoringStrategy`、`RhythmPolicy`、`DispatchPolicy` 独立封装，易于按需替换。
- **插件注册表（Registry）**：所有内外部感官统一实现 `Sense` 协议并注册至 `SenseRegistry`。

---

## 三、目录结构

```text
mind/
├── README.md
├── pyproject.toml
├── bin/mind                      # 统一 CLI 入口
├── config/
│   ├── mind.toml                 # 全局配置与感官插件注册
│   └── prompts/                  # think / execute / ask / report 任务书模板
├── src/mind/
│   ├── cli.py
│   ├── bootstrap.py              # 组合根 (Composition Root)
│   ├── domain/                   # 纯领域模型、状态机、事件、Ports 与策略
│   ├── application/              # 感知、思考、派发、审批、维护、日报、Tick 编排
│   └── infrastructure/           # SQLite、Markdown 视图、OpenClaw 适配、感官插件、向量相似度
├── tests/                        # 领域、应用与基础设施单元测试
└── data/                         # 运行时数据（Git 忽略：mind.db、inbox、results、reports、logs）
```

---

## 四、分级与通道规则

| 分级 | 语义 | 处理方式 |
|---|---|---|
| **L0** | 成品话 | 即时通道（10 分钟间隔、主人 10 分钟内说过话则跳过、超过 15 分钟过期不补发），**永不随机遗忘** |
| **L1** | 安全小事 | 45 分钟任务间隔，自动在 workspace 内执行；新产生时按概率（默认 20%）模拟「一闪而过」自然遗忘 |
| **L2** | 需授权决策 | 自动进入 `awaiting`，由 `ask` 轮向 Leng 请示，批准后进执行队列 |
| **L3** | 红线动作 | 涉及资金/删除/改配置/对外发消息，直接丢弃留痕，永不自主执行 |

---

## 五、常用操作

```bash
# 查看整体状态 / 感官插件列表
bin/mind status
bin/mind senses

# 触发一次感知或强制思考脉冲
bin/mind perceive --sense bilibili
bin/mind pulse --force --dry-run
bin/mind pulse --force

# 手动跑一次完整生命周期 tick
bin/mind tick

# 控制开关与方向
bin/mind pause
bin/mind resume
bin/mind direction "最近重点关注..."

# 审批与反馈
bin/mind approve <id前缀>
bin/mind drop <id前缀> "原因"
bin/mind feedback <id前缀> up|down
bin/mind set-level <id前缀> L0|L1|L2|L3

# 生成账本日报 / 归档 / 清理
bin/mind ledger
bin/mind compact
bin/mind cleanup
```

---

## 六、扩展新的世界感知（Sense）

### 方式 A：零代码配置轻量命令感官
在 `config/mind.toml` 中追加 `[[senses.commands]]`：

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

### 方式 B：编写 Python Sense 插件
1. 在 `src/mind/infrastructure/senses/` 新建模块，实现 `Sense` 协议（`name`、`kind`、`enabled`、`weight`、`cooldown_ms`、`perceive(ctx) -> list[Percept]`）；
2. 在 `src/mind/bootstrap.py` 的 `_build_sense_registry` 中注册即可，领域层与编排层无需任何修改。

---

## 七、运行测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
