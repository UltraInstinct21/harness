# Changelog

All notable changes to **Rath** (`rath-cli`) are documented in this file.

## [0.1.7] - 2026-12-31

### Fixed

- **OpenCode Zen free models under OpenCode 2.7.** The gateway now requires
  the current CLI system prompt and tool set; updated Zen free-tier request
  shaping (`provider/zen/prompt_v2.txt`, `tools.json`) to the 2.7.0 wording
  and tools, with the session date substituted at request time.
- **Provider-prefixed model IDs.** `-m provider/model` no longer keeps the
  prefix as part of the model ID when a config-default provider is set, and
  keyless free models requested via the paid Zen prefix route to the free
  lane instead of failing on the missing API key.

## [0.1.6] - 2026-12-31

### Changed

- **Provider-specific model browsing.** `/models` opens a provider chooser when multiple providers are available and loads only the selected provider's live catalog. Model selection and autocomplete no longer include hardcoded suggestions. The picker explains catalog failures and accepts a custom model ID.
- **OpenCode Zen setup.** Onboarding and `/connect` offer Zen with a Console API key. The Zen catalog includes free entries, and the legacy Zen Free catalog identifies free chat models from live input and output prices.

### Fixed

- **llama.cpp model discovery.** A bare local server URL uses `/v1` as its API base.

## [0.1.5] - 2026-12-31

### Added

- **First-run provider setup.** Rath guides new users through provider selection, credentials or a local server URL, and a test prompt. A successful test saves the connection and default model. Setup can be skipped and reopened with `/connect`.
- **Live catalogs in `/models`.** The picker loads available models in the background and supports filtering and custom model IDs. Built-in suggestions remain available when a catalog cannot be reached.

## [0.1.4] - 2026-12-29

### Added
- **3-tier hybrid context compaction & pinned prompt (`context.py`, `compact_mode`):**
  - Always pins the original user task prompt (Message 0, bounded to ≤25% of usable budget for giant pastes) at the start of active messages across all compactions so long runs never lose their original specification and preserve KV-cache prefix stability.
  - **Tier 1 watermark observation masking:** Batch-masks bulky older tool outputs (`> 600` chars) beyond the protected recent tail (last 2 tool exchanges + ~35% of budget) using a monotonic `masked_until` cursor with a 15% savings hysteresis gate—preserving KV cache, `tool_call_id` pairs, short outputs, and error clues.
  - **Tier 2 anchored iterative compaction (`hybrid` / `llm` / `local`):** Tracks a deduplicated `Files modified:` artifact trail, prioritizes recent progress over ancient history, budgets overhead + pinned prompt + summary *inside* `compact_target` to eliminate thrashing, and upgrades `model_summary` to structured Factory/Claude-style sections with calibrated overflow-proof input bounding and automatic local fallback.
  - Emergency observation masking fallback in reactive `ContextLengthError` recovery when a single giant tool output overflows context.
- **Interactive TUI MCP server manager (`/mcp`, `Ctrl+X p`):** Add, inspect, reconnect, toggle, edit, and remove trusted MCP servers—supporting both local `stdio` commands and remote Streamable HTTP URLs—with live tool registration/unregistration and persistence to `~/.config/rath/config.toml`.
- **Interactive TUI global & workspace skills manager (`/skills`, `/skill`, `Ctrl+X g`):** Create, edit, inspect, reload, promote workspace skills to global, remove, and import skills from local paths or Git URLs (exporting `create_global_skill`, `install_global_skill`, `remove_global_skill`, `validate_skill_name`).

### Changed
- **Compaction defaults:** Tuned defaults to `compact_threshold = 0.80` and `compact_target = 0.50` across CLI, TUI, ACP, and config for ~30% fresh headroom per compaction across any context window size.
- **Harbor eval scripts:** Removed the default 600s Rath-side cap in `bench/run_bench.sh` (letting Harbor's `task.toml` timeout govern) and configured resilient `[retry]` backoff in `bench/harbor_agent.py`.

## [0.1.3] - 2026-12-29

### Added
- **Dynamic context-window discovery (`rath_cli.provider.catalog`):** Automatically resolves model context limits for new or unlisted models without hardcoding—probing live `/models` endpoints (OpenRouter `context_length` / `top_provider.context_length`, vLLM/SGLang `max_model_len`, OpenCode `limit.context`), falling back to a 24h locally cached `models.dev/api.json` index (offline-safe, opt-out via `RATH_DISABLE_MODELS_DEV=1`), and self-healing by parsing server-reported token limits from `ContextLengthError` messages into `AgentState.learned_context_window`.
- **TUI dynamic probing on model switch:** Switching models in `/model` resets any stale learned context limit and asynchronously probes the newly selected provider/model.

### Fixed
- **Thinking-model length truncation recovery:** `Agent.run` now recovers from `finish_reason="length"` turns (including empty reasoning-only outputs) with bounded continuation nudges (`max_length_continuations=3`) instead of terminating prematurely.
- **No artificial `max_tokens` cap on OpenAI-compatible servers:** `ContextBuilder.build_request` omits `max_tokens` unless explicitly configured (keeping `reserve` strictly for compaction budgeting) and raises Anthropic's `DEFAULT_MAX_TOKENS` from `4096` to `16384`.
- **Live prompt-token compaction calibration & reactive recovery:** Calibrates context estimates against real provider `prompt_tokens`, classifies `llama.cpp` context overflow errors (`exceeds the available context size`, `exceed_context_size`, `context window`) as `ContextLengthError`, and force-compacts + retries on overflow.
- **Parallel `llama.cpp` per-slot context detection:** Divides `--ctx-size` / `ctx-size` by `--parallel` / `-np` when probing `/v1/models`.
- **Removed artificial tool/runtime caps & fixed `rg` outside-workspace grep:** Removed hard Pydantic `le=` caps on `run_shell` (`timeout`), `list_dir`, `glob`, and `grep`; fixed `_grep_rg` dropping matches when `allow_outside_workspace=True`; wired `budget.max_tool_output_chars` and spill directory into built-in tools; removed the default `tool_timeout` cap.
- **Harbor Terminal-Bench 4.1 support:** Updated `bench/` scripts and `harbor_agent.py` for `terminal-bench/terminal-bench-cpu-only`, ATIF trajectory sanitization, and Harbor skills support.

## [0.1.2] - 2026-12-29

### Changed
- **Clean PyPI project page:** Switched PyPI package description (`pyproject.toml` `readme`) to a dedicated, concise `docs/pypi.md` with absolute HTTPS links, removing raw Mermaid syntax, broken relative repo links, internal stage notes, and contributor/benchmark instructions from PyPI.

## [0.1.1] - 2026-12-29

### Changed
- **TUI-first initial setup:** Running `rath` interactively now launches directly into the TUI even when no model, provider, or API key is configured yet—automatically opening `/connect` (or `/model` if credentials already exist), advancing straight from saving an API key to model selection, letting keyless providers (`opencode_zen_free`, `llama_cpp`) pick models without an API key prompt, and saving the selected default provider & model to `~/.config/rath/config.toml`.
- **Workspace-anchored sessions:** Running `rath` in any directory (or passing `rath /path/to/project` / `--workspace`) sets that directory as the default workspace across tools, session storage, MCP servers, `.env` loading, and the agent's session system prompt.
- **Live `/settings` sync:** Editing `defaults.provider` or `defaults.model` in `/settings` now updates the active TUI session immediately in addition to persisting to `config.toml`.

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
