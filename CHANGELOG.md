# Changelog

All notable changes to **Rath** (`rath-cli`) are documented in this file.

## [0.1.0] - 2026-12-29

Initial open-source release of **Rath** (`rath-cli` / `rath_cli`) covering Stages 0–15:

### Added
- **Streaming LLM Core & Providers (Stages 0–3):** Async `httpx` streaming, WHATWG SSE parser, normalized `Message` / `StreamEvent` / `Usage` types, `ModelProvider` protocol, `ProviderRegistry`, OpenAI-compatible (OpenAI, OpenRouter, `llama.cpp`, OpenCode Zen) and Anthropic providers.
- **Tool Calling & Agent Loop (Stages 4–6):** Pydantic-validated `Tool` / `ToolRegistry`, `StreamAccumulator`, bounded `Agent.run` event loop, `LocalRuntime` with workspace path guards and process-group cancellation, built-in filesystem/shell/web/workflow tools, and `PermissionPolicy` (`read_only`, `ask`, `workspace`, `unrestricted`).
- **Interactive TUI & Headless CLI (Stage 7):** Monochrome `prompt_toolkit` + Rich full-screen TUI (`rath`) with slash commands, leader key (`Ctrl+X`), live diff/approval review, checklist panel, and scriptable headless `text`/`jsonl` mode.
- **Sessions & Context Compaction (Stages 8–9):** Append-only `0600` JSONL session tree under `~/.rath/sessions/` with `/tree`, `/branch`, `/switch`, `/export`, credential redaction, `AGENTS.md` guidance, and percentage-based auto/manual context compaction.
- **Configuration, Reliability & Observability (Stage 10):** Five-layer TOML/env/CLI config (`~/.config/rath/config.toml`, `.rath.toml`, `RATH_*`) with untrusted-repo security guards, equal-jitter exponential backoff + `Retry-After`, canonical `classify_error`, structured `0600` JSONL logging with `session_id`/`run_id` correlation, and cached-token USD cost estimation in `/usage`.
- **Extensibility (Stage 11):** Priority-ordered sync/async lifecycle `HookRegistry`, `@tool` decorator + `agent.register_tool()`, Markdown `SkillRegistry` with `/skill` + `load_skill` progressive disclosure, and explicit-trust `ExtensionManager`.
- **MCP Integration (Stage 12):** Official `mcp` SDK stdio `McpManager`, deterministic `mcp__<server>__<tool>` namespacing, secret-safe subprocess env sanitization, result normalization, `PermissionPolicy` enforcement, and `/mcp`.
- **ACP Interoperability (Stage 13):** Official `agent-client-protocol` `HarnessAcpAgent` and `rath-acp` stdio entry point supporting `initialize`, `new_session`, `load_session` replay, streaming `prompt`, remote `request_permission`, `set_session_mode`, and targeted `cancel`.
- **Testing & Optimizations (Stage 14):** Reorganized `tests/{unit,integration,e2e,fixtures}` suite, safe parallel execution for contiguous read-only tool batches, head-tail tool-output truncation in the agent loop, actionable error recovery hints, compaction line deduplication, and `DEFAULT_CODING_SYSTEM_PROMPT`.
- **Packaging, Branding & Migration (Stage 15):** Renamed distribution to `rath-cli` (import `rath_cli`, CLI `rath`, ACP `rath-acp`, proxy `rath-zen-proxy`) with safe automatic fallback for legacy `~/.config/harness/` config/credentials, `~/.harness/sessions/`, and `HARNESS_*` env vars; TUI `/settings` (`Ctrl+X s`) and masked `/connect` (`Ctrl+X k`) modals including `llama_cpp` base URL configuration; `--env-file`; MIT `LICENSE`; `CONTRIBUTING.md`; GitHub Actions CI; and wheel/sdist build verification.
