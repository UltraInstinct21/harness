# Dev Notes 5 — Core Agent Loop, Budgets, Cancellation & Error Recovery

Building on [Dev Notes 4](./dev-notes-4.md), Stage 5 combines `ModelProvider`, `StreamAccumulator`, and `ToolRegistry` into a standalone, event-driven `Agent` runtime with configurable execution budgets, safe provider retries, and cancellation cleanup—without introducing any graph framework or terminal coupling.

## Goal of This Milestone

Turn the provider and tool layers into a reusable autonomous agent (`async for event in agent.run(prompt, state=state):`) that executes multi-step tool calls, emits structured lifecycle events, enforces hard limits, and terminates reliably.

## What's Done

### 1. Agent Lifecycle Events (`src/harness/agent/events.py`)
- Defined `AgentEvent` discriminated union (10 frozen models): `RunStartedEvent`, `TurnStartedEvent`, `AgentTextDeltaEvent`, `MessageCompletedEvent`, `ToolExecutionStartedEvent`, `ToolExecutionCompletedEvent`, `UsageUpdatedEvent`, `RunCompletedEvent`, `RunCancelledEvent`, and `RunFailedEvent`.
- Defined `StopReason = Literal["completed", "max_turns", "max_tool_calls", "max_duration", "max_tokens"]` to distinguish normal completion from budget exhaustion.

### 2. Mutable State & Execution Budgets (`src/harness/agent/state.py`)
- Added `ExecutionBudget` (`max_turns`, `max_tool_calls`, `max_duration_seconds`, `max_total_tokens`, `max_tool_output_chars`).
- Added `AgentConfig` (model, system prompt, sampling params, `tool_timeout`, `max_provider_retries`, `retry_base_delay`, `budget`).
- Added mutable `AgentState` (`session_id`, `run_id`, `messages`, `status`, `turns`, `tool_calls_executed`, `total_usage`, `record_usage()`).

### 3. Core Agent Loop (`src/harness/agent/loop.py`)
- Implemented `Agent(provider, config, tools=None)` with `async def run(prompt, *, state=None) -> AsyncIterator[AgentEvent]`.
- Streams `ModelProvider` responses through `StreamAccumulator`, forwarding `AgentTextDeltaEvent` live to consumers.
- Enforces pre-turn budgets (`max_turns`, `max_duration`, `max_tokens`) and per-tool budgets (`max_tool_calls`, `max_duration`), truncating oversized tool results to `max_tool_output_chars`.
- Implements bounded retries for retryable `ProviderError`s (honoring `Retry-After` or exponential backoff), **only** when no text has been yielded on the current turn and never replaying side-effecting tools.
- Rolls back dangling assistant `ToolCallBlock` turns on budget exhaustion or `asyncio.CancelledError`, emits `RunCancelledEvent`, and re-raises `CancelledError`.
- Feeds malformed tool-call errors back as user messages (avoiding orphan `role="tool"` messages with unmatched `tool_call_id`s).

### 4. CLI Integration & Tests (`src/harness/cli.py`, `tests/test_agent_loop.py`)
- Updated `src/harness/cli.py` to drive `Agent` + persistent `AgentState` across interactive turns, pattern-matching `AgentEvent`s.
- Added 8 comprehensive tests in `tests/test_agent_loop.py` (`218 passed`) covering direct responses, parallel/multi-step tool calls, malformed/unknown tool recovery, output truncation, budget exhaustion, retries/fatal errors, and cancellation cleanup.

## Key Takeaways

- **Never leave unanswered `ToolCallBlock`s in history**: Tracking `incomplete_turn_start` and slicing `state.messages[incomplete_turn_start:]` on cancellation or mid-turn budget stop keeps conversation history valid for subsequent turns on OpenAI and Anthropic.
- **Retry only before side effects**: Retrying a `429`/`5xx` before any output or tool execution is safe; retrying after partial output or tool side effects is not.

## Next Steps

- Stage 6: Local execution runtime and built-in coding tools (`read_file`, `write_file`, `edit_file`, `list_files`, `grep`, and safe `shell` execution with workspace boundaries).
