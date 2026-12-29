// File paths are relative to src/rath_cli. The last column lists useful entry points.
type Source = [path: string, purpose: string, symbols: string];
type Area = {
  name: string;
  summary: string;
  lesson: number;
  files: Source[];
};

export const areas = {
  interface: {
    name: "Interfaces",
    summary:
      "Accept prompts and present progress in a terminal, script or editor.",
    lesson: 9,
    files: [
      [
        "cli/app.py",
        "Resolve flags and start the appropriate interface.",
        "cli, resolve_provider_and_model",
      ],
      [
        "cli/tui.py",
        "Run the interactive terminal and handle approvals.",
        "HarnessTUI",
      ],
      ["cli/headless.py", "Stream text or JSONL to scripts.", "run_headless"],
      [
        "cli/commands.py",
        "Route slash commands and suggest completions.",
        "handle_slash_command, SessionContext",
      ],
      [
        "cli/review.py",
        "Prepare diffs and inspect tool arguments before approval.",
        "approval_review, workspace_changes",
      ],
      [
        "cli/tui_dialogs.py",
        "Choose providers, models and settings.",
        "PickerDialog, InputDialog",
      ],
      [
        "cli/render.py",
        "Turn formatted content into terminal output.",
        "TerminalRenderer",
      ],
      [
        "cli/theme.py",
        "Style output and sanitize terminal text.",
        "sanitize_terminal_text",
      ],
      [
        "cli/tui_markdown.py",
        "Render Markdown while the reply streams.",
        "IncrementalMarkdownStream",
      ],
      [
        "cli/tui_transcript.py",
        "Lay out messages and expandable tool results.",
        "TranscriptBlock, ToolOutputBlock",
      ],
      [
        "cli/tui_state.py",
        "Track activity, drafts and the task checklist.",
        "ActivityState, checklist",
      ],
      [
        "cli/tui_scrollbar.py",
        "Calculate and draw the scrollbar.",
        "InteractiveScrollbarControl",
      ],
      [
        "cli/tui_clipboard.py",
        "Copy selected transcript text.",
        "copy_to_clipboard",
      ],
      ["acp/cli.py", "Launch rath-acp over standard input and output.", "main"],
      [
        "acp/agent.py",
        "Handle prompts and cancellation for each editor session.",
        "HarnessAcpAgent",
      ],
      [
        "acp/mapping.py",
        "Translate events and approval decisions for ACP clients.",
        "event_to_session_updates, map_permission_outcome",
      ],
    ],
  },
  loop: {
    name: "Agent loop",
    summary:
      "Build each request, process the response and decide when to stop.",
    lesson: 7,
    files: [
      [
        "agent/loop.py",
        "Run turns, retry eligible failures and coordinate tool calls.",
        "Agent, compute_retry_delay",
      ],
      [
        "agent/state.py",
        "Keep messages, counters and execution limits for a run.",
        "AgentState, AgentConfig, ExecutionBudget",
      ],
      [
        "agent/events.py",
        "Report text, tool progress and completion to consumers.",
        "AgentEvent, RunMetrics, RunCompletedEvent",
      ],
      [
        "agent/prompts.py",
        "Assemble the session’s system instructions.",
        "build_session_system_prompt",
      ],
      [
        "context.py",
        "Reserve reply space and compact older exchanges when needed.",
        "ContextBuilder, ContextError, project_instructions",
      ],
      [
        "types.py",
        "Define shared message, tool and streaming contracts.",
        "ModelRequest, StreamEvent, Message, ToolCallBlock, ToolResultBlock, Usage",
      ],
      [
        "tools/accumulator.py",
        "Join partial tool arguments and text from the stream.",
        "StreamAccumulator, AccumulatedResponse",
      ],
      [
        "hooks.py",
        "Let callbacks inspect, modify or reject proposed actions.",
        "HookRegistry, HookDecision",
      ],
      [
        "skills.py",
        "Discover SKILL.md files and load instructions on demand.",
        "SkillRegistry, make_load_skill_tool",
      ],
      [
        "extensions.py",
        "Load trusted Python modules and release their resources.",
        "ExtensionManager, ExtensionContext",
      ],
    ],
  },
  model: {
    name: "Providers",
    summary: "Translate the same model request into different streaming APIs.",
    lesson: 5,
    files: [
      [
        "provider/base.py",
        "Define the streaming protocol and shared error types.",
        "ModelProvider, ProviderError",
      ],
      [
        "provider/registry.py",
        "Find a provider factory by name.",
        "ProviderRegistry, ProviderConfig, create_default_registry",
      ],
      [
        "provider/openai.py",
        "Translate Chat Completions requests and streamed deltas.",
        "OpenAICompatibleProvider, openrouter_provider",
      ],
      [
        "provider/anthropic.py",
        "Translate Anthropic Messages and content blocks.",
        "AnthropicProvider",
      ],
      [
        "provider/llama_cpp.py",
        "Connect to a local llama.cpp server.",
        "LlamaCppProvider",
      ],
      [
        "provider/zen/providers.py",
        "Configure OpenCode Zen providers.",
        "opencode_zen_provider, opencode_zen_free_provider",
      ],
      ["provider/zen/calls.py", "Track Zen calls.", "ZenCalls"],
      ["provider/zen/proxy.py", "Run the local Zen proxy.", "ZenFreeProxy"],
      [
        "provider/zen/shape.py",
        "Map tool names to and from the wire format.",
        "shape_chat_body, restore_tool_names",
      ],
      [
        "provider/zen/sidecar.py",
        "Manage the auxiliary Zen transport process.",
        "BunSidecarTransport",
      ],
      [
        "provider/exceptions.py",
        "Re-export provider errors for callers.",
        "RateLimitError, ProviderConnectionError",
      ],
      [
        "sse.py",
        "Reassemble server-sent events across arbitrary network reads.",
        "SSEParser, iter_sse_events",
      ],
      [
        "client.py",
        "Keep the original streaming client available for older callers.",
        "LLMClient, StreamError, parse_stream_payload",
      ],
    ],
  },
  tools: {
    name: "Tool registry",
    summary:
      "Resolve tool names, check permissions and dispatch allowed calls.",
    lesson: 8,
    files: [
      [
        "tools/registry.py",
        "Look up handlers, enforce timeouts and return structured errors.",
        "ToolRegistry",
      ],
      [
        "permissions.py",
        "Apply overrides, session grants and the active permission mode.",
        "PermissionPolicy, PermissionDecision, ApprovalOutcome",
      ],
      [
        "tools/base.py",
        "Pair an argument schema with a handler.",
        "Tool, tool, ToolOutput, RawToolArgs",
      ],
      [
        "tools/builtin.py",
        "Register built-ins including read_file, edit_file, write_file and shell.",
        "register_builtin_tools, plan_edit",
      ],
      [
        "tools/fs.py",
        "Search, list, move or delete workspace files.",
        "make_grep_tool, make_glob_tool, make_list_dir_tool",
      ],
      [
        "tools/workflow.py",
        "Update a checklist or ask the user a question.",
        "TodoItem, make_todo_write_tool, make_ask_user_tool",
      ],
      [
        "tools/web.py",
        "Fetch web content and convert HTML to readable text.",
        "make_web_fetch_tool, WebFetchArgs",
      ],
      [
        "mcp/client.py",
        "Discover and call external MCP tools over stdio.",
        "McpManager, namespace_mcp_tool, normalize_mcp_result",
      ],
    ],
  },
  runtime: {
    name: "Local runtime",
    summary: "Perform file operations and launch commands in the project.",
    lesson: 8,
    files: [
      [
        "runtime/local.py",
        "Resolve workspace paths, write files atomically and manage subprocesses.",
        "LocalRuntime",
      ],
      [
        "runtime/base.py",
        "Specify the operations a replacement runtime must provide.",
        "Runtime, CommandResult, GrepResult",
      ],
    ],
  },
  session: {
    name: "Sessions",
    summary: "Record completed exchanges and restore a selected branch.",
    lesson: 10,
    files: [
      [
        "cli/sessions.py",
        "Record run events and keep track of the current branch.",
        "Conversation, tree_lines, resolve_id",
      ],
      [
        "session/base.py",
        "Define the session storage interface.",
        "SessionStore",
      ],
      [
        "session/jsonl.py",
        "Read and append workspace records on disk.",
        "JsonlSessionStore",
      ],
      [
        "session/models.py",
        "Follow parent IDs to replay a conversation.",
        "SessionTree, SessionEntry, MessageEntry",
      ],
      [
        "session/redaction.py",
        "Remove known secrets from stored values.",
        "redact, redact_text",
      ],
    ],
  },
  setup: {
    name: "Configuration and diagnostics",
    summary: "Load settings and credentials, log events and estimate costs.",
    lesson: 12,
    files: [
      [
        "__init__.py",
        "Expose the Python API without loading the terminal UI.",
        "Agent, ToolRegistry, ModelProvider",
      ],
      [
        "config.py",
        "Merge trusted settings, filtered project TOML, environment and flags.",
        "HarnessConfig, LoadedConfig, load_config",
      ],
      [
        "auth.py",
        "Resolve provider keys from the environment or private storage.",
        "AuthStore, resolve_api_key",
      ],
      [
        "observability.py",
        "Link structured logs to a session and run.",
        "configure_logging, bind_correlation, classify_error",
      ],
      [
        "accounting.py",
        "Estimate costs from reported token usage.",
        "UsageReport, lookup_pricing, estimate_cost_usd",
      ],
    ],
  },
} satisfies Record<string, Area>;

export type AreaId = keyof typeof areas;
export const areaIds = Object.keys(areas) as AreaId[];

export const milestones = [
  ["First response", "Stream a reply over HTTP and show it as it arrives."],
  [
    "Conversation history",
    "Pass prior turns back to the model and roll back failed requests.",
  ],
  [
    "Streaming client",
    "Separate the parser from the terminal and test it with recorded events.",
  ],
  [
    "Provider adapters",
    "Give OpenAI and Anthropic a shared request and event format.",
  ],
  ["Tool calls", "Assemble streamed arguments and dispatch named functions."],
  ["Agent loop", "Repeat model turns with budgets, retries and cancellation."],
  [
    "Workspace tools",
    "Read and edit files, run commands and request approval.",
  ],
  [
    "Terminal interfaces",
    "Show the same run interactively or stream JSONL to a script.",
  ],
  [
    "Saved sessions",
    "Persist messages, resume work and branch from a previous turn.",
  ],
  [
    "Context management",
    "Reserve reply space and compact older history. Later additions expanded search, local inference and terminal controls.",
  ],
  [
    "Configuration and logging",
    "Apply project settings safely and trace retries, timing and usage.",
  ],
  ["Extensions", "Add hooks, custom tools and Markdown skills."],
  ["MCP client", "Discover tools offered by separate server processes."],
  [
    "ACP adapter",
    "Let editors open sessions, display progress and handle approvals.",
  ],
  [
    "Testing and performance",
    "Run independent reads concurrently while preserving result order.",
  ],
  [
    "Release",
    "Package Rath with first-run setup, private credential storage and automated installation checks.",
  ],
];
