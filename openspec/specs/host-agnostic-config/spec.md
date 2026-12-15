# host-agnostic-config Specification

## Purpose

Establishes a host-agnostic configuration schema, placeholder-based prompt templates, repository privacy isolation, and conditional sense registration so Mind contains no personal identity defaults or host-specific paths in tracked source files.

## Requirements

### Requirement: Host-agnostic TOML configuration schema
Configuration SHALL be organized into neutral sections (`[mind]`, `[runtime]`, `[notifier]`, `[conversation]`, `[rhythm]`, `[filters]`, `[dispatch]`, `[ask]`, `[schedule]`, `[similarity]`, `[perception]`, and `[senses]`) with adapter-specific settings nested under adapter subsections such as `[runtime.openclaw]`, `[notifier.openclaw]`, and `[conversation.openclaw]`.

#### Scenario: Loading configuration without host sections
- **WHEN** Mind loads a configuration file containing only generic `[mind]` and `[runtime]`/`[notifier]`/`[conversation]` settings
- **THEN** configuration parsing succeeds using safe host-agnostic defaults (`noop`, `stdout`, `none`) without requiring any `[openclaw]` section

#### Scenario: Missing configuration file fallback
- **WHEN** no `config/mind.toml` file exists on disk and no `--config` or `MIND_CONFIG` override is provided
- **THEN** Mind starts cleanly in standalone generic mode with `noop` runtime, `stdout` notifier, and `none` conversation source

### Requirement: Zero personal identity or private path defaults in tracked files
Tracked source code, default configuration dataclasses, and tracked configuration examples MUST NOT contain hardcoded personal IDs, personal names, local host directories (such as `.openclaw` or local user home paths), or channel-specific defaults.

#### Scenario: Inspecting Python defaults and tracked repository files
- **WHEN** `config.py`, `bootstrap.py`, `cli.py`, `markdown_bank.py`, and all tracked files under `config/` are audited
- **THEN** generic placeholders or neutral defaults (such as `"Owner"`, `"Assistant"`, `"direct_message"`, and Mind-relative paths) are used instead of hardcoded personal names or user IDs

### Requirement: Templated prompt system and local persona override
Prompt templates under `config/prompts/` MUST use host- and persona-neutral phrasing with placeholders (`{{OWNER_NAME}}`, `{{AGENT_NAME}}`, `{{OWNER_ID}}`, `{{CHANNEL}}`, `{{BANK_PATH}}`, `{{MIND_BIN}}`), and `[mind].prompts_dir` MUST allow pointing a local deployment to a gitignored custom prompt directory.

#### Scenario: Rendering execution and approval prompts with configured identity
- **WHEN** `IdeationService`, `DispatchService`, `ApprovalService`, or `ReportService` renders a prompt template
- **THEN** identity and channel placeholders are substituted from configuration rather than hardcoded names or messaging platforms

#### Scenario: Using a local persona prompt directory
- **WHEN** `[mind].prompts_dir` points to a local directory such as `config/prompts.local`
- **THEN** Mind loads `think.md`, `execute.md`, `ask.md`, and `report.md` from that directory while keeping tracked `config/prompts/*.md` completely generic

### Requirement: Public template vs gitignored local deployment isolation
The repository SHALL track `config/mind.example.toml` and `config/examples/openclaw.toml`, while `config/mind.toml` and `config/prompts.local/` MUST be listed in `.gitignore` and untracked from Git without deleting live deployment files on disk.

#### Scenario: Preparing repository for public push
- **WHEN** `git status` and tracked files are checked
- **THEN** `config/mind.toml` and `config/prompts.local/` are excluded by `.gitignore` and not tracked by Git, while the live local instance continues reading `config/mind.toml` uninterrupted

### Requirement: Conditional optional sense registration
Optional external senses such as `bilibili` MUST be registered only when explicitly enabled and configured with a valid non-empty integration configuration rather than registered unconditionally with machine-specific default paths.

#### Scenario: Running Mind without external Bilibili tool configured
- **WHEN** `[senses.bilibili]` is absent or `call_script` is empty in configuration
- **THEN** `SenseRegistry` does not register `bilibili` with hardcoded local filesystem paths

### Requirement: Configurable human ledger view labels
`MarkdownBankProjector` and maintenance status messages SHALL support configurable titles, owner display names, and archive filename prefixes rather than hardcoding personal names.

#### Scenario: Rendering active ledger view for any owner
- **WHEN** `MarkdownBankProjector` renders active thoughts or monthly archives
- **THEN** header labels and archive filenames reflect configured `owner_name`, `bank_title`, and `archive_prefix`

### Requirement: 可选的 Mind 自主兴趣
系统 SHALL 在显式启用时复用思考回合的 public_interests，导出短期公开检索主题，MUST NOT 从对话、念头或默认词表直接构造搜索词。

#### Scenario: 有兴趣没有行动
- **WHEN** 收件箱只提供合规主题与空念头列表
- **THEN** 入库提交后只投影短主题及有效时间，不产生任务，不增加模型调用

#### Scenario: 重复和过期
- **WHEN** 重放同一收件箱或超过 72 小时
- **THEN** 重放不续期，过期词不能用于后续搜索

#### Scenario: 后台感知
- **WHEN** 配置使用插件共享发现
- **THEN** 只请求 sense 模式的短候选，线索不重复进入上下文，引用其 ID 的想法只记录观察

#### Scenario: 关闭集成
- **WHEN** 未启用共享兴趣
- **THEN** 不导出兴趣，保留显式关键词搜索适配能力
