export interface ModuleSpec {
  path: string;
  layer: string;
  visibility: "Public API" | "Internal" | "CLI Consumer" | "Test Suite" | "Legacy Track";
  responsibilities: string[];
  exports: string[];
}

export const MODULES: ModuleSpec[] = [
  {
    path: "src/harness/__init__.py",
    layer: "Package Root",
    visibility: "Public API",
    responsibilities: [
      "Re-exports 61 public symbols spanning harness.agent (17), harness.types (19), harness.provider (17), harness.tools (6), and backward-compatible LLMClient/StreamError (2).",
    ],
    exports: ["Agent", "AgentConfig", "AgentState", "AgentEvent", "ModelProvider", "ToolRegistry", "... (61 symbols)"],
  },
  {
    path: "src/harness/agent/loop.py",
    layer: "Layer 4: Agent Runtime",
    visibility: "Public API",
    responsibilities: [
      "Implements event-driven Agent(provider, config, tools=None) with async def run(prompt, *, state=None) -> AsyncIterator[AgentEvent].",
      "Forwards TextDeltaEvent live while feeding StreamAccumulator, enforces pre-turn and per-tool budgets, performs safe pre-output retries, truncates tool outputs, and rolls back incomplete_turn_start on interruption.",
    ],
    exports: ["Agent"],
  },
  {
    path: "src/harness/agent/state.py & events.py",
    layer: "Layer 4: State & Events",
    visibility: "Public API",
    responsibilities: [
      "Defines frozen ExecutionBudget and AgentConfig alongside mutable AgentState (session_id, run_id, messages, status, turns, tool_calls_executed, total_usage, record_usage()).",
      "Defines the 10-variant AgentEvent discriminated union and 5-value StopReason ('completed', 'max_turns', 'max_tool_calls', 'max_duration', 'max_tokens').",
    ],
    exports: ["AgentState", "AgentConfig", "ExecutionBudget", "AgentEvent", "StopReason", "RunStatus"],
  },
  {
    path: "src/harness/types.py",
    layer: "Domain Types",
    visibility: "Public API",
    responsibilities: [
      "Defines immutable Pydantic v2 models (FrozenModel) for cross-provider messages, tool specs, and streaming events.",
      "Provides ContentBlock and 8-variant StreamEvent discriminated unions, Usage with AliasChoices for OpenAI/Anthropic token field names, ToolSpec, ModelRequest, and ModelMetadata.",
    ],
    exports: ["Message", "ContentBlock", "StreamEvent", "Usage", "ToolSpec", "ModelRequest", "ModelMetadata"],
  },
  {
    path: "src/harness/tools/base.py, registry.py & accumulator.py",
    layer: "Layer 3: Tools & Stream Assembly",
    visibility: "Public API",
    responsibilities: [
      "Tool pairs a Pydantic BaseModel (args_model) with sync/async handlers and derives ToolSpec from model_json_schema().",
      "ToolRegistry runs tools with sorted specs, asyncio.to_thread sync offloading, timeouts, error normalization into ToolResultBlock(is_error=True), and CancelledError propagation.",
      "StreamAccumulator reassembles interleaved text deltas, parallel tool calls, and split usage into immutable AccumulatedResponse objects.",
    ],
    exports: ["Tool", "ToolRegistry", "StreamAccumulator", "AccumulatedResponse", "MalformedToolCall", "accumulate_stream()"],
  },
  {
    path: "src/harness/provider/base.py, exceptions.py & registry.py",
    layer: "Layer 3: Contracts, Errors & Registry",
    visibility: "Public API",
    responsibilities: [
      "Defines @runtime_checkable ModelProvider (plain def stream -> AsyncIterator[StreamEvent]), optional MetadataProvider, and the 8-class ProviderError hierarchy.",
      "Provides ProviderConfig (SecretStr API keys), ProviderRegistry, and create_default_registry() ('openai', 'openrouter', 'anthropic').",
    ],
    exports: ["ModelProvider", "MetadataProvider", "ProviderError", "ProviderConfig", "ProviderRegistry", "create_default_registry()"],
  },
  {
    path: "src/harness/provider/openai.py & anthropic.py",
    layer: "Layer 2: Provider Adapters",
    visibility: "Public API",
    responsibilities: [
      "OpenAICompatibleProvider (/chat/completions, function.parameters, _StreamNormalizer) + openrouter_provider().",
      "AnthropicProvider (/v1/messages, x-api-key, top-level system, role merging, input_schema, _AnthropicStreamNormalizer).",
    ],
    exports: ["OpenAICompatibleProvider", "openrouter_provider()", "AnthropicProvider"],
  },
  {
    path: "src/harness/cli.py",
    layer: "Layer 5: Consumer",
    visibility: "CLI Consumer",
    responsibilities: [
      "Entry point for the `harness` console script (`harness = 'harness.cli:main'`).",
      "Drives Agent with a session-scoped AgentState and pattern-matches AgentEvent variants (AgentTextDeltaEvent, ToolExecutionStartedEvent, ToolExecutionCompletedEvent, RunCompletedEvent, RunFailedEvent, RunCancelledEvent).",
    ],
    exports: ["main()", "_run()"],
  },
  {
    path: "src/harness/sse.py",
    layer: "Layer 1: Shared Wire Framing",
    visibility: "Internal",
    responsibilities: [
      "Implements provider-agnostic WHATWG SSE framing shared by OpenAI, Anthropic, and legacy client.py.",
      "Handles LF, CRLF, and CR line endings with trailing '\\r' hold-back, multi-line data joining, EOF flush(), and guaranteed upstream iterator aclose() in iter_sse_events().",
    ],
    exports: ["SSEEvent", "SSEParser", "iter_sse_events()"],
  },
  {
    path: "src/harness/client.py",
    layer: "Stage 2 Compatibility",
    visibility: "Legacy Track",
    responsibilities: [
      "Preserved backward-compatible Stage 2 LLMClient, StreamError, and parse_stream_payload (still exported and covered by 17 tests).",
    ],
    exports: ["LLMClient", "StreamError", "parse_stream_payload()"],
  },
  {
    path: "tests/ (11 test suites)",
    layer: "Verification",
    visibility: "Test Suite",
    responsibilities: [
      "218 deterministic offline tests covering the agent loop, types, tools, registry, accumulator, protocols, exceptions, OpenAI adapter, Anthropic adapter, SSE parser, legacy client, and cross-provider contract tests.",
    ],
    exports: ["218 passing tests"],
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
      "Event-driven Agent runtime emitting 10 typed AgentEvents, ExecutionBudget enforcement, pre-output provider retries, output truncation, incomplete_turn_start rollback, CLI migration, and 218 passing offline tests.",
  },
  {
    stage: "Stage 6",
    title: "Local execution runtime and built-in coding tools",
    status: "Next",
    summary:
      "Workspace-confined Runtime protocol and LocalRuntime (path resolution, atomic writes, process-group shell timeouts) plus built-in coding tools (read_file, write_file, edit_file, list_files, grep, shell).",
  },
  {
    stage: "Stage 7+",
    title: "Permissions, session persistence, context compaction, and MCP/ACP",
    status: "Planned",
    summary:
      "Human-in-the-loop approval hooks, JSONL session persistence, context window compaction, and external tool server protocols.",
  },
];
