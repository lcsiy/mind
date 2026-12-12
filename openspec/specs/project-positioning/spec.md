# project-positioning Specification

## Purpose

Realigns project documentation, package metadata, and CLI descriptions to accurately present Mind as a general-purpose AI self-driving mind engine where OpenClaw is one optional host integration scenario.

## Requirements

### Requirement: General-purpose project documentation and integration guide
`README.md` SHALL frame Mind as a general-purpose AI self-driving mind engine applicable to any AI agent or autonomous host, explain its Hexagonal Architecture and Host Adapter ports (`AgentRuntime`, `Notifier`, `ConversationSource`, `Sense`), provide a host-agnostic quickstart, and present OpenClaw as one concrete host integration example.

#### Scenario: Reviewing top-level README positioning
- **WHEN** a reader inspects the title, introduction, architecture diagram, and quickstart of `README.md`
- **THEN** Mind is described as a host-agnostic self-driving cognitive engine and OpenClaw appears only under the optional Host Adapters / Integration Example section

### Requirement: Host-agnostic package metadata and CLI help strings
`pyproject.toml` package metadata and `mind` CLI argument parser descriptions SHALL describe general-purpose cognitive mind capabilities without referencing OpenClaw or Feishu.

#### Scenario: Inspecting package metadata and CLI help
- **WHEN** `pyproject.toml` description and `mind --help` / `mind send --help` output are inspected
- **THEN** neither contains hardcoded references to OpenClaw or Feishu
