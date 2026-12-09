# Dev Notes 1 — Multi-Turn Chat Loop & Error Handling

Building on the single-prompt SSE prototype from [Dev Notes 0](./dev-notes-0.md), `src/harness/client.py` now runs as an interactive multi-turn CLI chat loop with conversation history and structured error recovery.

## Goal of This Milestone

Turn the one-off hardcoded completion script into a resilient multi-turn conversation loop that preserves context across turns, parses SSE chunks defensively, and recovers cleanly from API or network failures.

## What's Done

### 1. Upfront Configuration Validation (`src/harness/client.py`)
- Validated `OPENROUTER_API_KEY` and `MODEL_ID` at startup inside `main()` using `try/except KeyError`.
- Exits early with a clear message pointing to `.env` rather than failing mid-request.
- Cleaned out the commented-out scratch experiments from Milestone 0.

### 2. Interactive Multi-Turn Conversation Loop
- Replaced the hardcoded prompt with a `while True` REPL reading user input via `input()`.
- Added clean exit paths for typing `exit` (case-insensitive) as well as `KeyboardInterrupt` (`Ctrl+C`) and `EOFError` (`Ctrl+D`).
- Maintained an in-memory `messages` list (`[{"role": ..., "content": ...}]`) and sent the full message history on every request so the model retains prior turns.
- Added an explicit `"Content-Type": "application/json"` header alongside Bearer auth.

### 3. Streaming Accumulation & Safe History Updates
- Accumulated streamed text deltas into a `chunks` list while printing tokens live (`end="", flush=True`).
- Used Python's `try ... except ... else` clause so the assistant's reply (`"".join(chunks)`) is appended to `messages` **only** when the entire streaming response succeeds.

### 4. Defensive SSE Parsing & Error Recovery
- Wrapped chunk parsing (`json.loads` + `choices[0]["delta"].get("content")`) in `try/except (json.JSONDecodeError, KeyError, IndexError)` to skip keep-alive, metadata, or malformed chunks without breaking the stream.
- Handled `httpx` errors explicitly by category:
  - `httpx.TimeoutException` — reports request timeouts.
  - `httpx.HTTPStatusError` — awaits `e.response.aread()` before reading `e.response.text` (required for streaming responses) and logs the status code and body.
  - `httpx.RequestError` — reports connection and transport errors.
- Rolled back failed turns with `messages.pop()` inside each error handler so a failed prompt doesn't leave an orphaned `user` message in the conversation history.

## Key Takeaways

- **Streaming error bodies in `httpx`**: Inside `client.stream(...)`, the response body hasn't been buffered yet; calling `await e.response.aread()` is necessary before accessing `e.response.text` on an `HTTPStatusError`.
- **Atomic turn state**: Pairing `messages.pop()` in `except` blocks with `messages.append(...)` in the `else` block keeps the `user` / `assistant` turn history consistent even when requests fail mid-flight.

## Next Steps

- Reuse a single `httpx.AsyncClient` across turns (outside the `while True` loop) for connection pooling.
- Extract the streaming API call into a reusable LLM client class/function separate from the CLI loop.
- Introduce Pydantic models for messages, streaming chunks/events, and configuration.
- Add retry/backoff for transient errors (`429` / `5xx`), configurable system prompts, and groundwork for tool calling.
