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
      "Re-exports 45 public symbols spanning domain types, ToolSpec, protocols, exceptions, OpenAI/Anthropic adapters, ProviderRegistry, harness.tools (Tool, ToolRegistry, StreamAccumulator, accumulate_stream), and backward-compatible LLMClient/StreamError.",
    ],
    exports: ["ModelProvider", "ProviderRegistry", "Tool", "ToolRegistry", "StreamAccumulator", "... (45 symbols)"],
  },
  {
    path: "src/harness/types.py",
    layer: "Domain Types",
    visibility: "Public API",
    responsibilities: [
      "Defines immutable Pydantic v2 models (FrozenModel) for cross-provider messages, tool specs, and streaming events.",
      "Provides ContentBlock and 8-variant StreamEvent discriminated unions, Usage with AliasChoices for OpenAI/Anthropic token field names, ToolSpec, ModelRequest (with tools: list[ToolSpec]), and ModelMetadata.",
    ],
    exports: ["Message", "ContentBlock", "StreamEvent", "Usage", "ToolSpec", "ModelRequest", "ModelMetadata"],
  },
  {
    path: "src/harness/tools/base.py",
    layer: "Layer 3: Tools",
    visibility: "Public API",
    responsibilities: [
      "Defines frozen slotted Tool dataclass pairing a Pydantic BaseModel (args_model) with a sync or async handler and optional timeout.",
      "Enforces name regex (^[a-zA-Z0-9_-]{1,64}$), BaseModel subclass, and timeout > 0 invariants; derives .spec via args_model.model_json_schema(); normalizes outputs via _normalize_output().",
    ],
    exports: ["Tool"],
  },
  {
    path: "src/harness/tools/registry.py",
    layer: "Layer 3: Tools",
    visibility: "Public API",
    responsibilities: [
      "Stores Tools with duplicate protection, deterministic sorted list_tools() and to_specs(), and safe async execute(call, default_timeout=...).",
      "Offloads sync handlers via asyncio.to_thread for timeout enforcement, normalizes recoverable failures into ToolResultBlock(is_error=True), and lets asyncio.CancelledError propagate untouched.",
    ],
    exports: ["ToolRegistry"],
  },
  {
    path: "src/harness/tools/accumulator.py",
    layer: "Layer 3: Stream Assembly",
    visibility: "Public API",
    responsibilities: [
      "Pure StreamAccumulator state machine and accumulate_stream() helper returning immutable AccumulatedResponse objects.",
      "Reassembles interleaved text deltas, parallel tool calls keyed by call_id, empty '' args as {}, split usage counts, and MalformedToolCall records.",
    ],
    exports: ["StreamAccumulator", "AccumulatedResponse", "MalformedToolCall", "accumulate_stream()"],
  },
  {
    path: "src/harness/provider/base.py & exceptions.py",
    layer: "Layer 3: Contracts & Errors",
    visibility: "Public API",
    responsibilities: [
      "Defines @runtime_checkable ModelProvider (plain def stream -> AsyncIterator[StreamEvent]) and optional MetadataProvider protocols.",
      "Defines the 8-class ProviderError hierarchy (AuthenticationError, RateLimitError, ProviderUnavailableError, ProviderConnectionError, InvalidRequestError, ContextLengthError, UnsupportedCapabilityError) with retryable and retry_after metadata.",
    ],
    exports: ["ModelProvider", "MetadataProvider", "ProviderError", "RateLimitError", "... (8 errors)"],
  },
  {
    path: "src/harness/provider/openai.py",
    layer: "Layer 2: OpenAI / OpenRouter Adapter",
    visibility: "Public API",
    responsibilities: [
      "Translates ModelRequest (including tools as type='function' with parameters) to OpenAI /chat/completions JSON.",
      "Normalizes streaming text and indexed tool_calls via pure _StreamNormalizer, buffers HTTP 4xx/5xx error bodies inside client.stream(), and exposes openrouter_provider().",
    ],
    exports: ["OpenAICompatibleProvider", "openrouter_provider()", "message_to_openai()"],
  },
  {
    path: "src/harness/provider/anthropic.py",
    layer: "Layer 2: Anthropic Adapter",
    visibility: "Public API",
    responsibilities: [
      "Translates ModelRequest (including tools with input_schema) to /v1/messages with x-api-key and anthropic-version headers, top-level system extraction, default max_tokens=4096, and consecutive same-role merging.",
      "Normalizes typed SSE events (message_start, content_block_*, message_delta, message_stop, ping, error) and merges split input/output token counts via pure _AnthropicStreamNormalizer.",
    ],
    exports: ["AnthropicProvider"],
  },
  {
    path: "src/harness/provider/registry.py",
    layer: "Layer 3: Registry",
    visibility: "Public API",
    responsibilities: [
      "Provides ProviderConfig with SecretStr API key masking and normalized provider names.",
      "Maps provider names ('openai', 'openrouter', 'anthropic') to factory functions via ProviderRegistry and create_default_registry().",
    ],
    exports: ["ProviderConfig", "ProviderRegistry", "ProviderFactory", "create_default_registry()"],
  },
  {
    path: "src/harness/cli.py",
    layer: "Layer 4: Consumer",
    visibility: "CLI Consumer",
    responsibilities: [
      "Entry point for the `harness` console script (`harness = 'harness.cli:main'`).",
      "Zero httpx imports: creates a provider via create_default_registry(), sends ModelRequest, pattern-matches StreamEvent (TextDeltaEvent, ProviderErrorEvent, MessageEndEvent), and handles cancellation and rollback.",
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
    path: "tests/ (10 test suites)",
    layer: "Verification",
    visibility: "Test Suite",
    responsibilities: [
      "210 deterministic offline tests (0.61s runtime) covering types, tools, registry, accumulator, protocols, exceptions, OpenAI adapter, Anthropic adapter, SSE parser, legacy client, and cross-provider contract tests.",
    ],
    exports: ["210 passing tests"],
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
      "Immutable Pydantic v2 Message/StreamEvent unions, structural ModelProvider protocol, 8-class ProviderError hierarchy, OpenAI/OpenRouter and Anthropic adapters, ProviderRegistry, vendor-blind CLI, and shared contract tests.",
  },
  {
    stage: "Stage 4",
    title: "Native tool calling, ToolRegistry, and StreamAccumulator",
    status: "Completed",
    summary:
      "ToolSpec on ModelRequest with OpenAI/Anthropic serialization, Pydantic-backed Tool definitions, ToolRegistry with sync thread offloading, timeouts, and error normalization, plus StreamAccumulator for parallel tool calls (210 passing tests).",
  },
  {
    stage: "Stage 5",
    title: "Core agent loop and event-driven multi-turn runtime",
    status: "Next",
    summary:
      "Combine ModelProvider, StreamAccumulator, and ToolRegistry into a multi-turn think/act/observe agent loop with iteration limits, state transitions, and task cancellation.",
  },
  {
    stage: "Stage 6+",
    title: "Runtime permissions, persistence, context compaction, and MCP/ACP",
    status: "Planned",
    summary:
      "Human-in-the-loop approval hooks, JSONL session history persistence, context window compaction, and external tool server integrations.",
  },
];
