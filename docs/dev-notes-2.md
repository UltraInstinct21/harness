# Dev Notes 2 — Reusable Async Client, Generic SSE Parser & Streaming Tests

Building on [Dev Notes 1](./dev-notes-1.md), Stage 2 separates the reusable HTTP/streaming library from the interactive CLI, introduces a provider-agnostic SSE parser, adds deterministic cancellation cleanup, and covers everything with mocked async tests.

## Goal of This Milestone

Establish the async execution model for the harness: a reusable `LLMClient` with connection pooling, clean streaming via async generators, proper error/cancellation semantics, and fast deterministic tests with zero live API calls.

## What's Done

### 1. Library / CLI Separation & Reusable `LLMClient` (`src/harness/client.py`, `src/harness/cli.py`)
- Extracted `LLMClient` into `src/harness/client.py` with **no CLI I/O** (`print`, `input`, `load_dotenv`, or `os.environ`).
- Reuses a single `httpx.AsyncClient` configured once with `base_url`, `headers`, `timeout`, and optional `transport` (for dependency-injected testing).
- Implemented async context manager lifecycle (`__aenter__`, `__aexit__`, `aclose`) so callers can write `async with LLMClient(...) as client:`.
- Kept both `await client.generate(messages)` (non-streaming `POST`) and `async for chunk in client.stream(messages):` (async generator).
- Moved the interactive REPL into `src/harness/cli.py` and wired `[project.scripts] harness = "harness.cli:main"` in `pyproject.toml`.
- Re-exported `LLMClient` and `StreamError` in `src/harness/__init__.py`.

### 2. Generic, Provider-Agnostic SSE Parser (`src/harness/sse.py`)
- Implemented `SSEEvent` (`@dataclass(frozen=True, slots=True)`) and stateful incremental `SSEParser` (`feed` + `feed_line`) plus `iter_sse_events(...)`.
- Follows WHATWG SSE framing rules:
  - Splits events on blank lines and joins multi-line `data:` fields with `"\n"`.
  - Ignores `: comment` keep-alives and unknown fields; supports `event:`, `id:`, and `retry:`.
  - Strips at most one leading space after `":"`.
  - Handles LF (`\n`), CRLF (`\r\n`), and CR (`\r`), including splits across arbitrary network chunk boundaries.
  - Discards incomplete trailing events at EOF without a terminating blank line.
- Kept JSON decoding and `[DONE]` strictly out of `sse.py` so every future provider can reuse it.

### 3. Streaming Payload Parsing, Errors & Cancellation (`src/harness/client.py`, `src/harness/cli.py`)
- Added `StreamError` and pure helper `parse_stream_payload(data: str)` to handle:
  - Incremental text deltas while skipping empty deltas (`""` / `None`) and usage-only chunks (`choices: []`).
  - Completion detection via `[DONE]` and `finish_reason`.
  - Mid-stream API errors (`{"error": ...}` on HTTP 200), malformed JSON, and unexpected EOF before completion.
- Wrapped async generators in `contextlib.aclosing(...)` in both `LLMClient.stream()` and `cli.py` so early `break` or cancellation deterministically closes the underlying HTTP stream.
- Handled `asyncio.CancelledError` in `cli.py` (preserving partial output when available and re-raising so cancellation is never silently swallowed).
- Documented that closing the local HTTP stream does not guarantee immediate cancellation of server-side inference.

### 4. Deterministic Async Test Suite (`tests/test_sse.py`, `tests/test_client.py`)
- Added `pytest-asyncio` (`asyncio_mode = "auto"`) and configured Ruff in `pyproject.toml`.
- Added 10 unit tests in `tests/test_sse.py` for SSE framing edge cases.
- Added 17 unit and `httpx.MockTransport` async tests in `tests/test_client.py` covering `generate()`, 401/429/500 errors, `ConnectError`, `ReadTimeout`, streaming deltas/keep-alives/usage, interrupted streams, mid-stream API errors, early `break` with `aclosing`, and task cancellation cleanup (`27 passed`).

## Key Takeaways

- **`return` vs `yield` in async code**: A normal `async def` buffers and returns once at the end; an async generator (`async def ... -> AsyncIterator[str]` with `yield`) hands tokens to consumers as they arrive without coupling the library to `print()`.
- **Deterministic generator cleanup**: `contextlib.aclosing(...)` guarantees `aclose()` runs immediately on early `break` or cancellation rather than waiting for garbage collection.
- **Injectable `transport`**: Accepting `transport: httpx.AsyncBaseTransport | None` on `LLMClient` makes full HTTP + streaming + cancellation tests trivial with `httpx.MockTransport` and zero monkeypatching.

## Next Steps

- Stage 3: Define provider-independent message types, typed streaming events, a `ModelProvider` `Protocol`, and multi-provider adapters (OpenAI-compatible / OpenRouter, Anthropic, Ollama).
