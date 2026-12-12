# host-adapter-ports Specification

## Purpose

Defines host-agnostic domain ports and a declarative adapter registry so the Mind cognitive engine can integrate with any agent host, delivery channel, or conversation source without coupling core logic to a specific host implementation.

## Requirements

### Requirement: Host-agnostic agent runtime port
The core system SHALL interact with host execution runtimes exclusively through a host-agnostic `AgentRuntime` port that exposes preferred model inspection, task dispatch (`think`, `exec`, `ask`, `report`), and host maintenance cleanup without assuming host-specific session models or job prefixes in core services.

#### Scenario: Dispatching cognitive turns without host coupling
- **WHEN** an application service dispatches an ideation, execution, approval-ask, or report turn
- **THEN** it invokes the `AgentRuntime` port contract and MUST NOT assume OpenClaw CLI flags, named session keys, or host cron semantics inside domain or application layers

#### Scenario: Triggering maintenance cleanup via port
- **WHEN** maintenance cleanup runs
- **THEN** the service delegates host-side cleanup through `AgentRuntime.maintenance_cleanup` using configuration owned by the selected runtime adapter

### Requirement: Pluggable outbound notifier port
The system SHALL abstract owner/channel message delivery behind a `Notifier` port returning a structured delivery result, and the CLI `send` command MUST invoke this port rather than hardcoding a messaging channel or recipient mechanism.

#### Scenario: Sending an outbound message through configured notifier
- **WHEN** the user or an execution turn invokes `mind send`
- **THEN** the CLI delegates message delivery to the configured `Notifier` adapter and returns standardized JSON output containing delivery status and optional message identifier

#### Scenario: Dry-run delivery check
- **WHEN** `mind send --dry-run` is invoked
- **THEN** the configured `Notifier` validates inputs and returns the planned delivery payload without dispatching any external message

### Requirement: Pluggable conversation source port
The system SHALL abstract recent conversation retrieval and owner last-active timestamp lookup behind a `ConversationSource` port consumed by internal chat sensing and timing policies.

#### Scenario: Perceiving recent chat across different hosts
- **WHEN** the `recent_chat` sense executes during a perception cycle
- **THEN** it queries the active `ConversationSource` adapter rather than importing a host-specific database reader

#### Scenario: Operating with no conversation source
- **WHEN** the configured conversation adapter is `none`
- **THEN** owner last-active lookups return `0` and chat sensing produces a neutral empty-history summary without failing

### Requirement: Declarative adapter selection and built-in generic adapters
The composition root SHALL select runtime, notifier, and conversation adapters declaratively from configuration via adapter factories, and SHALL provide built-in host-agnostic adapters (`noop` and `command` runtimes, `stdout` and `command` notifiers, `none` and `jsonl` conversation sources).

#### Scenario: Bootstrapping Mind without any host plugin installed
- **WHEN** Mind starts with default configuration (`noop` runtime, `stdout` notifier, `none` conversation source)
- **THEN** all CLI commands (`status`, `perceive`, `pulse`, `ingest`, `dispatch`, `send`, `tick`) initialize and execute without requiring OpenClaw or external host binaries

#### Scenario: Integrating a custom host via command adapters
- **WHEN** a user configures `command` runtime or `command` notifier with external command templates
- **THEN** Mind dispatches prompts or messages by invoking the configured command cleanly without shell interpolation and propagates command success/failure

### Requirement: Clean architecture dependency boundary
Domain and application layers SHALL have zero direct imports from the infrastructure layer, including filesystem atomic-write helpers and concrete host clients.

#### Scenario: Static dependency audit
- **WHEN** source imports under `domain` and `application` are inspected
- **THEN** no module imports from `mind.infrastructure` or any host-specific module
