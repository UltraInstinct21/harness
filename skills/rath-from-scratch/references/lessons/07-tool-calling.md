# Lesson 07 — Tool Calls and Arguments

- **Unit:** III. Tools and the Agent Loop
- **Driving question:** Can the model read a file itself?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-6-native-tool-calling`
- **Fixture:** `assets/fixtures/tool_call_fragmented_sse.txt`
- **Reference code (reveal only after attempt):** `src/rath_cli/tools/accumulator.py`, `src/rath_cli/tools/registry.py`

## Learning Objectives
- Explain why LLMs never execute tools themselves — they emit structured **requests** that the harness validates and executes.
- Accumulate streamed, fragmented, interleaved tool-call JSON deltas keyed by call index/ID.
- Validate parsed arguments against a declared schema (e.g., Pydantic) **before** invoking a handler, and pair results using `tool_call_id`.

## Prerequisites
- Lesson 06 completed (normalized provider `StreamEvent`s).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show the learner 4 lines from `fixtures/tool_call_fragmented_sse.txt`:
- `index=0, id="call_read_1", name="read_file", arguments='{"pa'`
- `index=1, id="call_read_2", name="read_file", arguments='{"path": "test_'`
- `index=0, arguments='th": "maths.py"}'`
- `index=1, arguments='maths.py"}'`

**Ask and wait:**
> "Why can't we call `json.loads()` on each incoming tool delta as it arrives? And notice BOTH calls have the same tool name `read_file` — if we append all fragments into a single string buffer, what happens?"

## 2. Offline Experiment
Have the learner inspect `fixtures/tool_call_fragmented_sse.txt` and try concatenating fragments naively (producing corrupt JSON `'{"pa{"path": "test_th": "maths.py"}maths.py"}'`) versus grouping by `index` (producing two clean objects: `{"path": "maths.py"}` and `{"path": "test_maths.py"}`).

## 3. Core Concept & Tradeoff
- **Mental model:** Treat a tool call as **untrusted structured data**:
  1. **Advertise:** Send each tool's `name`, `description`, and JSON Schema (derived from one typed model so schema and validator never drift!).
  2. **Accumulate:** Buffer argument JSON fragments per call index in a `StreamAccumulator`; parse JSON only when the stream ends.
  3. **Validate:** Validate parsed dicts against the schema before running any handler.
  4. **Pair by ID:** Attach `tool_call_id` to every `ToolResult` (success or error) so out-of-order or same-named calls always match up.
- **Tradeoff:** Schema validation guarantees the *shape* of arguments (`path` is a non-empty `str`), **not** safety (`path` could still be `"/etc/passwd"`). Authorization and workspace checks belong in a separate layer (Lesson 09).

## 4. Scoped Implementation Exercise
Ask the learner to build:
1. `StreamAccumulator` in `accumulator.py` that consumes normalized `TextDeltaEvent` and `ToolCallDeltaEvent(index, id, name, arguments_delta)` events from `fixtures/tool_call_fragmented_sse.txt` and produces an `AccumulatedResponse(text, tool_calls, malformed_calls)`.
2. A tiny `ToolRegistry` with a `read_file` tool (validated via Pydantic `ReadFileArgs(path: str)` or explicit validator) that reads `sandbox/maths.py` and returns `ToolResult(tool_call_id=call.id, output=..., is_error=False)`.

**Acceptance check:**
- Parsing `fixtures/tool_call_fragmented_sse.txt` yields text `"Let me inspect both files."` and 2 complete tool calls (`call_read_1` -> `maths.py`, `call_read_2` -> `test_maths.py`).
- Calling `registry.execute(call)` with missing `path` returns a structured `ToolResult(is_error=True, ...)` instead of crashing the whole process!

**Graduated Hints:**
- *L1:* "What dict key reliably connects the first chunk (`id='call_read_1'`) with the later chunk that omits `id` and `name`?"
- *L2:* "Track `_pending: dict[int, PendingToolCall]` keyed by `index`, appending `arguments_delta` strings until `finalize()`."
- *L3:* Outline `PendingToolCall(id, name, fragments: list[str])` and `json.loads("".join(p.fragments))` inside `try/except json.JSONDecodeError`.

## 5. Deliberate Stress Test
Feed TWO broken tool calls into their accumulator + registry:
1. Truncated/malformed JSON arguments: `'{"path": "maths.py'` (no closing brace).
2. Valid JSON with wrong types: `{"path": 123}` or `{}` (missing `path`).
Verify that **neither crashes the harness** — both become a structured error linked to the original `tool_call_id` so the model can self-correct on the next turn!

## 6. Common Misconceptions
- **"The LLM executes `read_file`."** Clarify: the LLM only outputs JSON tokens; the harness executes Python code on the user's machine.
- **"A tool validation error should raise an uncaught exception and abort the run."** Clarify: returning the validation error as a `ToolResult(is_error=True)` lets the model fix its own typo on the next turn!

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Two `read_file` requests from the same turn finish in reverse order. Why can't we match results back to requests by tool name or completion order?"

**Bridge to Lesson 08:**
> "Our `ToolRegistry` just read `sandbox/maths.py` and returned `def add(a, b): return a - b`. Right now our program prints that result and exits — the model never even saw the file contents! Who sends the result back, and what stops the model from asking for `maths.py` forever?"
