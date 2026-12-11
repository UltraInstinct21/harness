# Dev Notes 3 — Type System, Provider Abstraction & Registry

Building on [Dev Notes 2](./dev-notes-2.md), Stage 3 decouples the harness from any specific LLM vendor by introducing provider-independent message/event types, a structural `ModelProvider` `Protocol`, normalized provider exceptions, OpenAI/OpenRouter and Anthropic adapters, a `ProviderRegistry`, and shared contract tests.

## Goal of This Milestone

Make the core harness and CLI completely provider-agnostic so the same consuming application can talk to multiple LLM wire formats (OpenAI-compatible / OpenRouter and Anthropic Messages API) without changing a line of core logic.

## What's Done

### 1. Provider-Independent Types & Model-Level Events (`src/harness/types.py`)
- Defined immutable Pydantic v2 models (`FrozenModel` with `ConfigDict(frozen=True)`):
  - `ContentBlock` discriminated union: `TextBlock`, `ToolCallBlock`, `ToolResultBlock`.
  - `Message` (`role: Role`, `content: list[ContentBlock]`) with `.text` property and factory constructors (`user`, `assistant`, `system`, `tool_result`).
  - `Usage` accepting both OpenAI (`prompt_tokens`/`completion_tokens`) and Anthropic (`input_tokens`/`output_tokens`) via `AliasChoices`.
  - `ModelMetadata` and `ModelRequest` (with validated `temperature` and `max_tokens`).
  - `StreamEvent` discriminated union covering all 8 model-level events: `MessageStartEvent`, `TextDeltaEvent`, `ToolCallStartEvent`, `ToolCallDeltaEvent`, `ToolCallEndEvent`, `UsageEvent`, `MessageEndEvent`, and `ProviderErrorEvent`.

### 2. `ModelProvider` Protocol & Exception Hierarchy (`src/harness/provider/base.py`, `exceptions.py`)
- Defined `@runtime_checkable class ModelProvider(Protocol)` using plain `def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]: ...` (required for async generator methods in Python protocols) plus `name`, `aclose`, and async context manager methods.
- Separated optional capability reporting into `MetadataProvider(Protocol)`.
- Added normalized exception hierarchy (`ProviderError`, `AuthenticationError`, `RateLimitError` with `retry_after`, `ProviderUnavailableError`, `ProviderConnectionError`, `InvalidRequestError`, `ContextLengthError`, `UnsupportedCapabilityError`) with `retryable` flags.

### 3. Provider Adapters (`src/harness/provider/openai.py`, `anthropic.py`)
- **`OpenAICompatibleProvider` + `openrouter_provider`**: Translates `ModelRequest` to `/chat/completions`, supports `stream_options: {"include_usage": True}`, normalizes streaming text + indexed `tool_calls`, maps `"tool_calls"`/`"function_call"` → `"tool_use"`, and normalizes HTTP/network errors.
- **`AnthropicProvider`**: Translates `ModelRequest` to `/v1/messages` with `x-api-key` + `anthropic-version` headers, extracts top-level `system`, defaults required `max_tokens`, maps `tool` messages to `user` `tool_result` blocks (merging consecutive same-role messages), normalizes Anthropic's typed SSE events (`message_start`, `ping`, `content_block_*`, `message_delta`, `message_stop`, `error`), combines split `input_tokens`/`output_tokens`, and maps `529` overloaded errors to `ProviderUnavailableError`.
- Both adapters isolate SSE JSON state machines into pure, I/O-free normalizer classes (`_StreamNormalizer`, `_AnthropicStreamNormalizer`) and reuse `iter_sse_events` from `src/harness/sse.py`.

### 4. Provider Registry & CLI Migration (`src/harness/provider/registry.py`, `src/harness/cli.py`)
- Added `ProviderConfig` (with `SecretStr` masking for `api_key`), `ProviderRegistry` (`register`, `create`, `list_providers`, `__contains__`), and `create_default_registry()` pre-loaded with `"openai"`, `"openrouter"`, and `"anthropic"`.
- Migrated `src/harness/cli.py` to consume `ModelProvider` via `create_default_registry()` and pattern-match `StreamEvent`s (`match event:`), removing all `httpx` imports from the CLI.

### 5. Test Suite (`200 passed`)
- Added unit tests for types (`tests/test_types.py`), protocols (`tests/test_model_provider.py`), exceptions (`tests/test_provider_exceptions.py`), OpenAI adapter (`tests/test_openai_provider.py`), Anthropic adapter (`tests/test_anthropic_provider.py`), registry (`tests/test_provider_registry.py`), and shared contract tests (`tests/test_provider_contract.py`) verifying identical behavior across both wire formats.

## Key Takeaways

- **Protocol async generators**: Declare `def stream(...) -> AsyncIterator[...]` (not `async def`) in a `Protocol` so type checkers treat it as an async iterator rather than a coroutine.
- **Canonical events pay off immediately**: Even though OpenAI and Anthropic have completely different request schemas, headers, usage splits, and SSE event formats, normalizing both to `StreamEvent` + `"tool_use"` lets the CLI (and future agent loop) stay 100% provider-blind.
- **Pure normalizers**: Separating stateful JSON-to-`StreamEvent` translation from HTTP streaming keeps adapters small, readable, and trivial to test.

## Next Steps

- Stage 4: Native tool calling—tool definitions, JSON Schema generation, `ToolRegistry`, argument validation, streaming tool-call accumulation, and safe tool execution.
