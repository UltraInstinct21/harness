# Dev Notes 4 — Native Tool Calling, Tool Registry & Stream Accumulation

Building on [Dev Notes 3](./dev-notes-3.md), Stage 4 adds native LLM tool calling from scratch: provider-independent `ToolSpec` declarations, Pydantic-backed `Tool` definitions, a `ToolRegistry` with timeout and error normalization, and a pure `StreamAccumulator` that reassembles streamed text and parallel tool calls into complete assistant messages.

## Goal of This Milestone

Enable any registered Python function (sync or async) to be exposed to models as a JSON Schema, invoked safely with validated arguments, and returned to the model as structured `ToolResultBlock`s—without using `eval()` or coupling tool definitions to any provider.

## What's Done

### 1. Provider-Independent Tool Schemas (`src/harness/types.py`, `src/harness/provider/`)
- Added `ToolSpec(FrozenModel)` (`name`, `description`, `input_schema`) and `ModelRequest.tools: list[ToolSpec]`.
- Updated `OpenAICompatibleProvider` (`{"type": "function", "function": {"name", "description", "parameters"}}`) and `AnthropicProvider` (`{"name", "description", "input_schema"}`) to serialize `request.tools` only when non-empty.

### 2. Executable `Tool` Definitions (`src/harness/tools/base.py`)
- Implemented `@dataclass(frozen=True, slots=True) class Tool` pairing a Pydantic `args_model: type[BaseModel]` with a sync or async `handler` and optional `timeout`.
- Enforced invariants at construction time (`^[a-zA-Z0-9_-]{1,64}$` tool name regex, `BaseModel` subclass check, `timeout > 0`).
- Derived `.spec` directly from `args_model.model_json_schema()` so schema and runtime validation never drift.
- Added `_normalize_output` (`None`, `str`, `BaseModel`, `dict`/`list`, fallback `str`) and `invoke()` supporting both sync and async handlers via `inspect.isawaitable`.

### 3. `ToolRegistry` & Error Normalization (`src/harness/tools/registry.py`)
- Implemented `ToolRegistry` with `register(..., overwrite=False)`, `get`, sorted `list_tools` / `to_specs`, `__contains__`, and `__len__`.
- Implemented `execute(call: ToolCallBlock, *, default_timeout=None) -> ToolResultBlock`:
  - Offloads sync handlers via `asyncio.to_thread` so `asyncio.wait_for` can enforce timeouts on both sync and async tools.
  - Normalizes all recoverable failures—unknown tool, Pydantic `ValidationError`, `TimeoutError`, and unexpected handler exceptions—into `ToolResultBlock(is_error=True)` so the model can self-correct on its next turn.
  - Lets `asyncio.CancelledError` propagate untouched.

### 4. Streaming Tool-Call Accumulation (`src/harness/tools/accumulator.py`)
- Implemented `StreamAccumulator` (pure state machine) and `accumulate_stream(...)` returning an immutable `AccumulatedResponse` (`message`, `finish_reason`, `usage`, `message_id`, `model`, `malformed_tool_calls`, `error`).
- Supports interleaved text and multiple parallel tool calls keyed by `call_id`, empty `""` arguments for zero-arg tools, split-usage `total_tokens` recomputation, and `MalformedToolCall.to_tool_result()` for invalid JSON, non-object JSON, or unclosed tool calls.

### 5. Tests (`tests/test_tools.py`, `210 passed`)
- Added 10 tests covering `Tool` schema/invocation/invariants, `ToolRegistry` lookup/errors/timeouts/cancellation, `StreamAccumulator` parallel/malformed/unclosed calls, Anthropic `tools` serialization, and a full 2-turn mocked OpenAI tool-calling round trip.

## Key Takeaways

- **Schema + validation from one source of truth**: Using a Pydantic `BaseModel` for `args_model` generates the JSON Schema sent to the LLM *and* validates untrusted model arguments at runtime.
- **Recoverable errors belong in `ToolResultBlock(is_error=True)`**: Crashing the harness on a bad tool argument or unknown tool name breaks the loop; returning a concise error block lets the model fix its own call.
- **Timeouts on sync tools need `asyncio.to_thread`**: `asyncio.wait_for` can only interrupt `await` points, so offloading sync handlers keeps the event loop responsive and enforces timeouts cleanly.

## Next Steps

- Stage 5: Core agent loop—combining `ModelProvider`, `StreamAccumulator`, and `ToolRegistry` into an event-driven multi-turn agent runtime with state, iteration limits, and cancellation.
