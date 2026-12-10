export interface ModuleSpec {
  path: string;
  layer: string;
  visibility: "Public API" | "Internal" | "CLI Consumer" | "Test Suite" | "Scaffold";
  responsibilities: string[];
  exports: string[];
}

export const MODULES: ModuleSpec[] = [
  {
    path: "src/harness/__init__.py",
    layer: "Package Root",
    visibility: "Public API",
    responsibilities: [
      "Defines the narrow public surface of the harness package.",
      "Re-exports LLMClient and StreamError via __all__ while keeping wire-level SSE helpers internal.",
    ],
    exports: ["LLMClient", "StreamError"],
  },
  {
    path: "src/harness/cli.py",
    layer: "Layer 3: Consumer",
    visibility: "CLI Consumer",
    responsibilities: [
      "Entry point for the `harness` console script (`harness = 'harness.cli:main'`).",
      "Loads `.env` credentials (`OPENROUTER_API_KEY`, `MODEL_ID`) and owns the in-memory `messages` conversation list.",
      "Manages `async with LLMClient(...)` lifecycle, wraps `client.stream(messages)` in `contextlib.aclosing(...)`, renders live deltas, and performs atomic turn rollback or partial preservation on cancellation.",
    ],
    exports: ["main()", "_run()"],
  },
  {
    path: "src/harness/client.py",
    layer: "Layer 2: Async HTTP & Payload",
    visibility: "Public API",
    responsibilities: [
      "Owns a single persistent `httpx.AsyncClient` for HTTP keep-alive connection pooling across turns.",
      "Accepts an injectable `transport: httpx.AsyncBaseTransport | None` for zero-monkeypatch deterministic testing.",
      "Implements non-streaming `generate(messages)` and async-generator `stream(messages)`.",
      "Decodes OpenAI/OpenRouter JSON payloads (`parse_stream_payload`), distinguishes completion signals (`finish_reason` and `[DONE]`), and raises `StreamError` on malformed JSON, mid-stream HTTP-200 errors, or premature EOF.",
    ],
    exports: ["LLMClient", "StreamError", "parse_stream_payload()"],
  },
  {
    path: "src/harness/sse.py",
    layer: "Layer 1: Wire Framing",
    visibility: "Internal",
    responsibilities: [
      "Implements provider-agnostic WHATWG Server-Sent Events framing on incremental UTF-8 text chunks.",
      "Handles LF (`\\n`), CRLF (`\\r\\n`), and CR (`\\r`) line endings across arbitrary chunk boundaries via trailing `\\r` hold-back.",
      "Parses `data:`, `event:`, `id:`, `retry:`, and `: comment` lines; joins multi-line `data:` fields with `\\n`; discards incomplete trailing events at EOF.",
      "Zero knowledge of JSON or `[DONE]` so future Anthropic and local providers reuse it unchanged.",
    ],
    exports: ["SSEEvent", "SSEParser", "iter_sse_events()"],
  },
  {
    path: "tests/test_sse.py & tests/test_client.py",
    layer: "Verification",
    visibility: "Test Suite",
    responsibilities: [
      "27 deterministic tests (`pytest` + `pytest-asyncio` with `asyncio_mode = 'auto'`) requiring zero network access or API keys.",
      "10 SSE framing unit tests in `tests/test_sse.py`.",
      "6 pure `parse_stream_payload` tests and 11 `httpx.MockTransport` async tests in `tests/test_client.py` (using `TrackingByteStream` and `asyncio.Event` gates).",
    ],
    exports: ["27 passing tests"],
  },
  {
    path: "src/harness/types.py & src/harness/provider/",
    layer: "Stage 3 Scaffold",
    visibility: "Scaffold",
    responsibilities: [
      "Empty untracked scaffolding created in the working tree for Stage 3.",
      "Will house Pydantic message/event schemas, a `ModelProvider` `Protocol`, and multi-provider adapters (OpenRouter/OpenAI-compatible, Anthropic, Ollama).",
    ],
    exports: ["In progress (Stage 3)"],
  },
];

export interface RoadmapMilestone {
  stage: string;
  title: string;
  status: "Completed" | "Scaffolded" | "Planned";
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
    title: "Reusable LLMClient, WHATWG SSEParser, aclosing, and 27 mock-HTTP tests",
    status: "Completed",
    summary:
      "Clean 3-layer separation (sse.py, client.py, cli.py), pooled httpx.AsyncClient, StreamError, deterministic cancellation cleanup, and TrackingByteStream tests.",
  },
  {
    stage: "Stage 3",
    title: "Typed messages, normalized ModelEvents, and multi-provider Protocol",
    status: "Scaffolded",
    summary:
      "Populate src/harness/types.py (activating Pydantic) and src/harness/provider/ with a ModelProvider Protocol plus OpenRouter/OpenAI, Anthropic, and Ollama adapters reusing sse.py.",
  },
  {
    stage: "Stage 4+",
    title: "Streaming tool-call assembly, agent loop, runtime permissions, and persistence",
    status: "Planned",
    summary:
      "JSON Schema tool definitions, incremental tool argument buffering during streaming, core think/act/observe agent loop, JSONL session history, and context compaction.",
  },
];
