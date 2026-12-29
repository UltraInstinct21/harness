# Lesson 08 — The Agent Loop

- **Unit:** III. Tools and the Agent Loop
- **Driving question:** Who takes the next turn?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-7-core-agent-loop`
- **Reference code (reveal only after attempt):** `src/rath_cli/agent/loop.py`, `src/rath_cli/agent/state.py`

## Learning Objectives
- Implement the core **agent loop** (model -> tool execution -> append results -> model -> repeat until final answer).
- Enforce explicit **execution budgets** (`max_turns`, `max_tool_calls`, `max_duration`) with distinct **stop reasons**.
- Explain why a single model turn can trigger multiple tool executions and why turn limits alone cannot bound tool count.

## Prerequisites
- Lesson 07 completed (`StreamAccumulator` + `ToolRegistry` with `read_file`).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Walk through what happened at the end of Lesson 07:
- Turn 1: User asks `"Fix add(2, 3) in maths.py"`. Model replies with `ToolCall(id="call_1", name="read_file", args={"path": "maths.py"})`.
- Our program runs `read_file` and gets `"def add(a, b):\n    return a - b\n"`.

**Ask and wait:**
> "If we now call the model a second time, what exact sequence of messages must be in the conversation history so the model knows it already asked for `maths.py` and here is the answer? And how does our loop know when to STOP looping?"

## 2. Offline Experiment
Create a deterministic 2-turn `ScriptedMockProvider`:
- Call 1 returns `ToolCall(id="call_1", name="read_file", args={"path": "maths.py"})`.
- Call 2 inspects the incoming messages: if a `tool` result containing `"return a - b"` is present for `"call_1"`, it returns plain text `"Found the bug in maths.py: change return a - b to return a + b."` (no tool calls!).
Trace how **zero tool calls in the assistant response** is the natural termination signal.

## 3. Core Concept & Tradeoff
- **Mental model:** An **agent** is simply a `while True` loop wrapping a model call + tool dispatch:
  1. Check pre-turn budget (`turns_used >= budget.max_turns` -> stop with `"max_turns"`).
  2. Stream & accumulate model response; increment `turns_used`.
  3. Append assistant message (text + any tool calls) to `state.messages`.
  4. If `not response.tool_calls`: stop with `"completed"`.
  5. Otherwise check tool budget, execute each requested tool, append `ToolResult` messages to `state.messages`, and loop!
- **Tradeoff:** Tight budgets protect against runaway loops and bills, but can interrupt legitimate multi-file tasks; preserving explicit `stop_reason` (`"completed"`, `"max_turns"`, `"max_tool_calls"`, `"cancelled"`) lets callers tell the difference.

## 4. Scoped Implementation Exercise
Ask the learner to implement `run_agent(provider, registry, prompt, budget)` in `agent_loop.py` **without budgets first**, verify the 2-turn `ScriptedMockProvider` finishes with `"completed"`, and **then** add `ExecutionBudget(max_turns: int | None, max_tool_calls: int | None)` returning `RunResult(final_text, stop_reason, turns_used, tool_calls_used)`.

**Acceptance check (offline `pytest`):**
1. Text-only mock reply finishes in 1 turn with `stop_reason="completed"`.
2. 2-turn mock (`read_file` -> final explanation) finishes in 2 turns, 1 tool call, `stop_reason="completed"`.
3. Infinite-loop mock (always requests `read_file`) stops cleanly at `max_turns=3` with `stop_reason="max_turns"` and never makes a 4th model request!

**Graduated Hints:**
- *L1:* "Check your loop condition: if `max_turns=3`, should you check `turns_used >= max_turns` *before* or *after* sending the 4th request?"
- *L2:* "Increment `turns_used` when a turn begins (or check `>= max_turns` at the top of the `while` loop), and check `tool_calls_used + len(calls) > max_tool_calls` before running tools."
- *L3:* Show the 12-line `while True:` loop skeleton with pre-turn check, stream, append assistant, break if no tool calls, run tools, append tool results.

## 5. Deliberate Stress Test
Create a `GreedyMockProvider` that emits **5 `read_file` calls in Turn 1** while `budget = ExecutionBudget(max_turns=5, max_tool_calls=2)`.
Ask: *"What happens if your budget only checks `max_turns`?"*
Have them verify `max_tool_calls=2` stops execution before running all 5 calls!

## 6. Common Misconceptions
- **"One model turn = one tool call."** Clarify: one assistant reply can request many parallel tool calls.
- **"When a budget hits, raise an exception and lose the state."** Clarify: returning a structured `stop_reason` while preserving `AgentState` lets the user inspect partial work or continue with a higher limit.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why does an agent loop need *both* `max_turns` and `max_tool_calls` (instead of just `max_turns`), and why must we preserve a distinct `stop_reason`?"

**Bridge to Lesson 09:**
> "Our loop can now read `maths.py` and diagnose the bug automatically! Next we give it `edit_file` and `shell` so it can actually apply `return a + b` and run `pytest`. Should a model-proposed file edit or shell command run automatically without anyone approving it?"
