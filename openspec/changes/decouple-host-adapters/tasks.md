# Tasks

## 1. Domain Ports & Application Layer Decoupling

- [x] 1.1 Extract `atomic_write` to `src/mind/shared/fs.py` (with `src/mind/shared/__init__.py`) and update `markdown_bank.py` and `ReportService` to use it, verifying via import scan that `domain/` and `application/` have zero `mind.infrastructure` imports.
- [x] 1.2 Add `DeliveryResult` to `src/mind/domain/models.py` and update `src/mind/domain/ports.py` with host-agnostic `AgentRuntime` (`preferred_model`, `maintenance_cleanup`), `Notifier`, and `ConversationSource` protocols; update existing test fakes and verify `domain` unit tests pass.
- [x] 1.3 Refactor `IdeationService`, `DispatchService`, `ApprovalService`, `MaintenanceService`, `ReportService`, and `PerceptionService` to consume `ConversationSource`, updated `AgentRuntime`, and host/owner/channel prompt placeholders via a shared template helper, removing hardcoded session names/prefixes and `owner_id` assumptions; update and run application unit tests with `-W error`.

## 2. Built-in Host-Agnostic Adapters & Registry

- [x] 2.1 Implement `src/mind/infrastructure/adapters/registry.py` (`AdapterRegistry` for runtime, notifier, and conversation factories) and built-in `src/mind/infrastructure/adapters/noop.py` (`NoopAgentRuntime`, `StdoutNotifier`, `NullConversationSource`); verify container bootstrap works with zero external host config.
- [x] 2.2 Implement `src/mind/infrastructure/adapters/command.py` (`CommandAgentRuntime`, `CommandNotifier`) and `src/mind/infrastructure/adapters/jsonl_conversation.py` (`JsonlConversationSource`) with no shell interpolation; add unit tests covering command execution, failure propagation, dry-run, and JSONL transcript parsing.

## 3. OpenClaw Adapter Package Relocation

- [x] 3.1 Move OpenClaw modules into `src/mind/infrastructure/adapters/openclaw/` (`cli_client.py`, `session_reader.py`, `runtime.py`, `notifier.py`), implement `AgentRuntime`, `Notifier`, and `ConversationSource` (with configurable `owner_name`, `agent_name`, and `channel`, preserving ACP named-session dispatch, `--tools "*"`, `event_zstd` decoding, and no model fallback), and remove old `src/mind/infrastructure/openclaw/`.
- [x] 3.2 Update and run OpenClaw adapter unit tests (`test_openclaw_session_reader.py`, runtime/notifier tests verifying custom `owner_name`/`agent_name`, channel selection, and `maintenance_cleanup`), confirming all pass with `-W error`.

## 4. Host-Agnostic Configuration, Senses, Bank View & CLI

- [x] 4.1 Replace `OpenClawSettings` in `src/mind/infrastructure/config.py` with neutral dataclasses (`MindSettings`, `RuntimeSettings`, `NotifierSettings`, `ConversationSettings`), zero personal defaults, and `prompts_dir` resolution; add config parsing tests covering generic TOML, missing-file fallback, and OpenClaw adapter sub-tables.
- [x] 4.2 Update `RecentChatSense` to depend only on `ConversationSource`, `MemoryGlimpseSense` to require explicit `memory_dir`, `MarkdownBankProjector` to accept configurable `bank_title`/`owner_name`/`archive_prefix`, and `bootstrap.py` to build via `AdapterRegistry` and conditionally register `BilibiliSense` only when `call_script` is configured; update sense/projector unit tests and verify with `-W error`.
- [x] 4.3 Update `src/mind/cli.py` to route `mind send` through `container.notifier.send(...)` and replace OpenClaw/Feishu wording in CLI parser help with host-agnostic descriptions; verify `mind --help`, `mind send --dry-run`, and `mind status` in unit/CLI smoke tests.

## 5. Prompt Templating, Public Examples & Live Local Isolation

- [x] 5.1 Copy current personalized prompts to `config/prompts.local/`, add `config/mind.toml` and `config/prompts.local/` to `.gitignore`, and rewrite tracked `config/prompts/{think,execute,ask,report}.md` to use `{{OWNER_NAME}}`, `{{AGENT_NAME}}`, `{{OWNER_ID}}`, `{{CHANNEL}}`, `{{BANK_PATH}}`, and `{{MIND_BIN}}` placeholders; verify tracked prompts render cleanly in tests.
- [x] 5.2 Add `config/mind.example.toml` (standalone host-agnostic defaults) and `config/examples/openclaw.toml` (OpenClaw host integration example with zero real IDs), migrate local live `config/mind.toml` to the new schema (pointing `prompts_dir = "config/prompts.local"`), and run `git rm --cached config/mind.toml` while verifying the live file on disk remains intact and ignored by Git.

## 6. Project Positioning & Documentation

- [x] 6.1 Rewrite `README.md` and `pyproject.toml` description to present Mind as a general-purpose AI self-driving mind engine (documenting the Hexagonal ports, built-in adapters, generic quickstart, and placing OpenClaw in a "Host Integration Example: OpenClaw" section), and verify README commands match `bin/mind` CLI behavior.

## 7. Full Verification, Review & Delivery

- [x] 7.1 Run the full test suite (`PYTHONPATH=src python3 -W error -m unittest discover -s tests -v`), audit `git grep` on tracked files for personal IDs/names/hardcoded OpenClaw defaults, and verify live `bin/mind status`, `bin/mind send --dry-run`, `bin/mind pulse --force --dry-run`, and `bin/mind tick`.
- [x] 7.2 Run local CodeRabbit CLI review on the changes and resolve any valid findings.
- [x] 7.3 Commit the decoupled codebase and push to `origin main` via SSH (`git@github.com:lcsiy/mind.git`), verifying remote push succeeds.

## Workflow follow-up

- Run `openspec validate decouple-host-adapters --strict` and `openspec archive decouple-host-adapters` after review and verification complete, then push the archived spec update via SSH.
