export interface ModuleSpec {
  path: string;
  layer: string;
  visibility: "Public API" | "Internal" | "CLI Consumer" | "Test Suite" | "Legacy Track";
  responsibilities: string[];
  exports: string[];
}

export const MODULES: ModuleSpec[] = [
  {
    path: "src/rath_cli/__init__.py",
    layer: "Package Root",
    visibility: "Public API",
    responsibilities: [
      "Exposes the agent, message types, providers, tools, permissions and runtime without importing terminal UI libraries.",
    ],
    exports: ["Agent", "LocalRuntime", "PermissionPolicy", "ModelProvider", "ToolRegistry", "... (113 symbols)"],
  },
  {
    path: "src/rath_cli/cli/ (app, tui, render, commands, theme, headless, review)",
    layer: "Layer 5: Terminal UI & Headless CLI",
    visibility: "CLI Consumer",
    responsibilities: [
      "Typer entry point (app.py) handling flags (--prompt, --model, --provider, --workspace, --permission-mode, --output, --system, --max-turns, --continue, --session), OpenRouter slug resolution, and piped stdin detection.",
      "Full-screen monochrome HarnessTUI (tui.py) built on prompt_toolkit.Application with pinned bottom bar, live off-screen Rich ANSI Markdown (render.py + theme.py), slash commands with autocomplete/auto-suggest (commands.py), live task tracking, tool review, inline asyncio.Future approvals, and per-turn Ctrl+C cancellation.",
      "Headless runner (headless.py) writing text or JSONL AgentEvents to stdout, diagnostics to stderr, and POSIX exit codes (0, 1, 2, 130).",
    ],
    exports: ["app", "main()", "HarnessTUI", "run_headless()", "TerminalRenderer", "handle_slash_command()"],
  },
  {
    path: "src/rath_cli/cli/sessions.py",
    layer: "Layer 5: Session recording",
    visibility: "CLI Consumer",
    responsibilities: [
      "Resolve ID prefixes, track the current writer’s tip, save completed messages and usage, and export the selected path.",
    ],
    exports: ["Conversation", "select()", "resolve_id()", "tree_lines()"],
  },
  {
    path: "src/rath_cli/session/ (base, models, jsonl, redaction)",
    layer: "Session storage and replay",
    visibility: "Public API",
    responsibilities: [
      "Validate versioned records, follow parent IDs and rebuild AgentState from complete exchanges on one branch.",
      "Partition logs by workspace, filter sensitive values and coordinate readers and writers with POSIX file locks.",
    ],
    exports: ["SessionStore", "JsonlSessionStore", "SessionEntry", "SessionTree", "SessionError"],
  },
  {
    path: "src/rath_cli/runtime/base.py & local.py",
    layer: "Layer 3: Execution Runtime",
    visibility: "Public API",
    responsibilities: [
      "Defines @runtime_checkable Runtime protocol for workspace paths, directory listing, file search, changes and command execution and immutable CommandResult.",
      "LocalRuntime confines file operations to the workspace by default via Path.resolve() + is_relative_to(), binary sniffing, same-directory atomic writes preserving POSIX mode, and start_new_session=True + os.killpg process-group cleanup.",
    ],
    exports: ["Runtime", "LocalRuntime", "CommandResult"],
  },
  {
    path: "src/rath_cli/permissions.py",
    layer: "Layer 3: Execution Policy",
    visibility: "Public API",
    responsibilities: [
      "Implements PermissionPolicy across four modes (read_only, ask, workspace, unrestricted) with per-tool overrides, session approvals (allow_once, allow_session, deny), and non-blocking headless denial.",
    ],
    exports: ["PermissionPolicy", "PermissionDecision", "PermissionMode", "PolicyAction", "ApprovalOutcome", "ApprovalHandler"],
  },
  {
    path: "src/rath_cli/tools/ (builtin, fs, web, workflow)",
    layer: "Layer 3: Built-in Coding Tools",
    visibility: "Public API",
    responsibilities: [
      "Search with list_dir, glob and grep. Inspect files with read_file, change them with write_file, edit_file, move_file or delete_file, and run commands with shell.",
      "web_fetch retrieves HTTP content and todo_write replaces the checklist. Passing a question handler adds ask_user to the default registry.",
    ],
    exports: ["create_builtin_tools()", "register_builtin_tools()", "truncate_head_tail()", "make_*_tool()"],
  },
  {
    path: "src/rath_cli/agent/loop.py, state.py & events.py",
    layer: "Layer 4: Agent Runtime",
    visibility: "Public API",
    responsibilities: [
      "Event-driven Agent(provider, config, tools, permission_policy) yielding 10 typed AgentEvents.",
      "Applies optional limits on turns, tool calls, time and tokens, plus tool output clipping, pre-output provider retries, and incomplete_turn_start rollback on cancellation or mid-turn stop.",
    ],
    exports: ["Agent", "AgentState", "AgentConfig", "ExecutionBudget", "AgentEvent", "StopReason"],
  },
  {
    path: "src/rath_cli/types.py",
    layer: "Domain Types",
    visibility: "Public API",
    responsibilities: [
      "Defines immutable Pydantic v2 models (FrozenModel) for cross-provider messages, tool specs, and streaming events.",
      "Provides ContentBlock and 8-variant StreamEvent discriminated unions, Usage with AliasChoices for OpenAI/Anthropic token field names, ToolSpec, ModelRequest, and ModelMetadata.",
    ],
    exports: ["Message", "ContentBlock", "StreamEvent", "Usage", "ToolSpec", "ModelRequest", "ModelMetadata"],
  },
  {
    path: "src/rath_cli/tools/base.py, registry.py & accumulator.py",
    layer: "Layer 3: Tool Core & Assembly",
    visibility: "Public API",
    responsibilities: [
      "Tool pairs a Pydantic BaseModel (args_model) with sync/async handlers and derives ToolSpec from model_json_schema().",
      "ToolRegistry enforces PermissionPolicy before running tools, offloads sync handlers via asyncio.to_thread, normalizes recoverable failures into ToolResultBlock(is_error=True), and lets CancelledError propagate.",
      "StreamAccumulator reassembles interleaved text deltas, parallel tool calls, and split usage into immutable AccumulatedResponse objects.",
    ],
    exports: ["tool", "Tool", "ToolRegistry", "StreamAccumulator", "AccumulatedResponse", "MalformedToolCall", "accumulate_stream()"],
  },
  {
    path: "src/rath_cli/provider/ (base, exceptions, openai, anthropic, llama_cpp, zen, registry)",
    layer: "Layer 2 & 3: Providers",
    visibility: "Public API",
    responsibilities: [
      "Defines @runtime_checkable ModelProvider (plain def stream -> AsyncIterator[StreamEvent]), 8-class ProviderError hierarchy, ProviderConfig (SecretStr), and create_default_registry().",
      "OpenAICompatibleProvider (/chat/completions) and AnthropicProvider (/v1/messages) translate requests and normalize SSE chunks via pure state machines.",
    ],
    exports: ["ModelProvider", "ProviderError", "ProviderRegistry", "OpenAICompatibleProvider", "AnthropicProvider"],
  },
  {
    path: "src/rath_cli/sse.py",
    layer: "Layer 1: Shared Wire Framing",
    visibility: "Internal",
    responsibilities: [
      "Implements provider-agnostic WHATWG SSE framing shared by OpenAI, Anthropic, and legacy client.py.",
      "Handles LF, CRLF, and CR line endings with trailing '\\r' hold-back, multi-line data joining, EOF flush(), and guaranteed upstream iterator aclose().",
    ],
    exports: ["SSEEvent", "SSEParser", "iter_sse_events()"],
  },
  {
    path: "src/rath_cli/client.py",
    layer: "Stage 2 Compatibility",
    visibility: "Legacy Track",
    responsibilities: [
      "Preserved backward-compatible Stage 2 LLMClient, StreamError, and parse_stream_payload (still exported and covered by 17 tests).",
    ],
    exports: ["LLMClient", "StreamError", "parse_stream_payload()"],
  },
  {
    path: "src/rath_cli/context.py",
    layer: "Layer 4: Request construction",
    visibility: "Public API",
    responsibilities: [
      "Pause automatic compaction for unknown windows. For known windows, estimate input costs and reserve room for output. Build a bounded request without changing original messages.",
      "Check local excerpts or a provider summary before saving the new compaction boundary.",
    ],
    exports: ["ContextBuilder", "ContextError", "project_instructions()"],
  },
  {
    path: "src/rath_cli/config.py",
    layer: "Configuration",
    visibility: "Public API",
    responsibilities: ["Merge user settings, filtered project TOML, environment and flags. Validate budgets, retry limits and permissions."],
    exports: ["load_config", "HarnessConfig", "LoadedConfig"],
  },
  {
    path: "src/rath_cli/observability.py and accounting.py",
    layer: "Run diagnostics",
    visibility: "Public API",
    responsibilities: ["Correlate JSONL events by session and run, classify failures and estimate cost using cached and uncached token counts."],
    exports: ["configure_logging", "bind_correlation", "classify_error", "lookup_pricing", "estimate_cost_usd"],
  },
  {
    path: "src/rath_cli/hooks.py and extensions.py",
    layer: "Extension lifecycle",
    visibility: "Public API",
    responsibilities: ["Run ordered callbacks around agent actions. Load explicitly trusted Python modules and release resources in reverse registration order."],
    exports: ["HookRegistry", "HookContext", "HookDecision", "ExtensionManager", "ExtensionContext"],
  },
  {
    path: "src/rath_cli/skills.py",
    layer: "Skill discovery and loading",
    visibility: "Public API",
    responsibilities: ["Discover SKILL.md metadata and fetch bounded instructions on request. Active skills share the context budget with project guidance and history."],
    exports: ["SkillRegistry", "LoadedSkill", "make_load_skill_tool"],
  },
  {
    path: "src/rath_cli/mcp/client.py",
    layer: "MCP client",
    visibility: "Public API",
    responsibilities: ["Launch trusted stdio servers, register their tools, normalize responses and close sessions."],
    exports: ["McpManager", "McpServerInfo", "namespace_mcp_tool", "normalize_mcp_result", "sanitize_mcp_env"],
  },
  {
    path: "src/rath_cli/acp/",
    layer: "Editor adapter",
    visibility: "Public API",
    responsibilities: ["Serve ACP over stdio, translate agent events, request approval and restore editor sessions."],
    exports: ["HarnessAcpAgent", "event_to_session_updates", "map_permission_outcome", "history_to_session_updates"],
  },
  {
    path: "tests/ (unit, integration, e2e, fixtures)",
    layer: "Verification",
    visibility: "Test Suite",
    responsibilities: [
      "408 tests covering unit components, integration layers (ACP, MCP, extensions, TUI /settings & /connect, context compaction, session replay, branching, UI/ACP import isolation), and deterministic temporary-repo E2E workflows.",
    ],
    exports: ["408 collected tests"],
  },
];

export interface RoadmapMilestone {
  stage: string;
  title: string;
  status: "Completed" | "Next" | "Planned";
  summary: string;
}

export const ROADMAP_BRIDGE: RoadmapMilestone[] = [
  {
    stage: "Stage 0",
    title: "Project setup and first SSE prototype",
    status: "Completed",
    summary:
      "uv + Python 3.14 package layout and first raw streaming POST request to OpenRouter.",
  },
  {
    stage: "Stage 1",
    title: "Multi-turn REPL, error rollback, and first unit tests",
    status: "Completed",
    summary:
      "Interactive conversation history, try/except/else atomic turns, HTTP error handling, and pure parse_sse_line tests.",
  },
  {
    stage: "Stage 2",
    title: "Reusable LLMClient, WHATWG SSEParser, aclosing, and mock-HTTP tests",
    status: "Completed",
    summary:
      "Clean library/CLI separation, pooled httpx.AsyncClient, StreamError, deterministic cancellation cleanup, and TrackingByteStream tests.",
  },
  {
    stage: "Stage 3",
    title: "Type system, ModelProvider protocol, OpenAI/Anthropic adapters, and registry",
    status: "Completed",
    summary:
      "Immutable Pydantic v2 Message/StreamEvent unions, structural ModelProvider protocol, 8-class ProviderError hierarchy, OpenAI/OpenRouter and Anthropic adapters, ProviderRegistry, and shared contract tests.",
  },
  {
    stage: "Stage 4",
    title: "Native tool calling, ToolRegistry, and StreamAccumulator",
    status: "Completed",
    summary:
      "ToolSpec on ModelRequest with OpenAI/Anthropic serialization, Pydantic-backed Tool definitions, ToolRegistry with sync thread offloading, timeouts, and error normalization, plus StreamAccumulator for parallel tool calls.",
  },
  {
    stage: "Stage 5",
    title: "Core agent loop, execution budgets, retries, and cancellation rollback",
    status: "Completed",
    summary:
      "Event-driven Agent runtime emitting 10 typed AgentEvents, ExecutionBudget enforcement, pre-output provider retries, output truncation, and incomplete_turn_start rollback.",
  },
  {
    stage: "Stage 6",
    title: "Local execution runtime, built-in coding tools, and permission policy",
    status: "Completed",
    summary:
      "Swappable Runtime protocol, LocalRuntime (path confinement, atomic writes, process-group killpg), read_file/write_file/edit_file/shell, head/tail truncation with spill_dir, and four-mode PermissionPolicy.",
  },
  {
    stage: "Stage 7",
    title: "Monochrome interactive TUI, slash commands, and headless CLI",
    status: "Completed",
    summary:
      "Typer + Rich + Prompt Toolkit CLI package strictly isolated to src/rath_cli/cli/: pinned-bar dark monochrome TUI, live ANSI Markdown, slash commands with autocomplete/auto-suggest, inline Future approvals, headless text/JSONL modes, and 247 passing tests.",
  },
  {
    stage: "Stage 8",
    title: "Session persistence, resumption, and conversation branching",
    status: "Completed",
    summary:
      "Both CLI modes save workspace sessions in JSONL. Resume a branch, inspect its tool history or export its ancestry.",
  },
  {
    stage: "Stage 9",
    title: "Context compaction",
    status: "Completed",
    summary:
      "Reserve output tokens and compact older messages while keeping the original branch intact.",
  },
  {
    stage: "After Stage 9",
    title: "More tools, local inference and terminal controls",
    status: "Completed",
    summary:
      "Expanded workspace search, file operations, web access, checklists and questions. Added llama.cpp and Zen adapters, session and model pickers, configurable compaction and optional run limits.",
  },
  {
    stage: "Stage 10",
    title: "Configuration, reliability and usage accounting",
    status: "Completed",
    summary:
      "Filter project configuration, retry transient failures with jitter, correlate JSONL events and separate token counts from estimated costs.",
  },
  {
    stage: "Stage 11",
    title: "Hooks, custom tools and Markdown skills",
    status: "Completed",
    summary: "Extend the loop with ordered callbacks, typed tools and on-demand skills. Python extensions require explicit trust.",
  },
  {
    stage: "Stage 12",
    title: "MCP client tools",
    status: "Completed",
    summary: "Discover tools over stdio and route calls through the existing permission policy.",
  },
  {
    stage: "Stage 13",
    title: "ACP integration",
    status: "Completed",
    summary: "Stream editor updates, request approvals, cancel prompts and replay saved sessions over stdio via rath-acp.",
  },
  {
    stage: "Stage 14",
    title: "Testing architecture and harness optimizations",
    status: "Completed",
    summary: "Reorganized tests into unit/integration/e2e/fixtures, added safe parallel read-only tool batches, head-tail truncation, and actionable error recovery hints.",
  },
  {
    stage: "Stage 15",
    title: "Rath packaging, interactive setup and release",
    status: "Completed",
    summary: "Packaged rath-cli (import rath_cli, CLI rath), added /settings and masked /connect modals with 0600 auth.json, MIT license, and GitHub Actions CI.",
  },
];
