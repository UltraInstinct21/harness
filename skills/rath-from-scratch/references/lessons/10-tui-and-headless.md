# Lesson 10 — Terminal and Headless Modes

- **Unit:** IV. Sessions and Configuration
- **Driving question:** Can a terminal and a script share an agent?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-9-tui-and-headless-cli`
- **Reference code (reveal only after attempt):** `src/rath_cli/agent/events.py`, `src/rath_cli/cli/headless.py`, `src/rath_cli/cli/tui.py`

## Learning Objectives
- Refactor the agent loop into a **UI-free async event stream** (`AsyncIterator[AgentEvent]`).
- Build two completely separate consumers over the same event stream: a human-readable terminal renderer and a strict **stdout JSONL** headless runner.
- Keep diagnostics/warnings on `stderr` so `stdout` remains valid machine-parseable JSONL, and handle non-interactive approvals safely.

## Prerequisites
- Lesson 09 completed (agent loop with tools and permissions).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Our agent fixes `maths.py` nicely in an interactive terminal. Now our CI pipeline runs:
`echo "Fix maths.py" | my-agent --output jsonl | jq .`
Suddenly `jq` crashes with `parse error: Invalid numeric literal` because the agent printed `Thinking...` or a spinner to `stdout` — and then the CI job hangs forever waiting for `[y/n]` approval!

**Ask and wait:**
> "Where did those two bugs come from? And how can one agent loop feed both a rich interactive terminal (that can prompt `[y/n]`) and a silent CI pipeline (that pipes every stdout line into `jq`)?"

## 2. Offline Experiment
Have the learner emit 4 sample `AgentEvent` objects (`TextDelta`, `ToolStart`, `ToolEnd`, `RunFinished`) plus one warning string.
Show what happens when the warning goes to `sys.stdout` vs `sys.stderr` when piped through `python3 -c "import sys, json; [json.loads(line) for line in sys.stdin]"`.

## 3. Core Concept & Tradeoff
- **Mental model:** The agent loop **never** writes to stdout/stderr or reads stdin. It yields typed `AgentEvent`s (`TurnStart`, `TextDelta`, `ToolCallStart`, `ToolCallEnd`, `ApprovalNeeded`, `RunEnd`).
  - **Interactive TUI consumer:** renders markdown/diffs/spinners and supplies an interactive `ApprovalHandler` (e.g., resolving an `asyncio.Future` when the user hits `y`/`s`/`n`).
  - **Headless JSONL consumer:** writes `event.to_json() + "\n"` to `stdout` with `flush=True`, sends all diagnostics/errors to `stderr`, and supplies a deny-by-default approval policy (never blocks on stdin!).
- **Tradeoff:** Streaming structured events makes automation rock-solid, but live events are ephemeral — once the terminal closes, they are gone unless persisted (Lesson 11).

## 4. Scoped Implementation Exercise
Ask the learner to:
1. Convert `run_agent()` to an async generator yielding `AgentEvent` dataclasses (`TextDelta`, `ToolStart`, `ToolEnd`, `RunEnd`).
2. Write `render_human(events, out)` (prints clean readable transcript) and `render_jsonl(events, out, err)` (writes one JSON object per line to `out` with flush, warnings to `err`).
3. Verify in `pytest` that **every single line** emitted by `render_jsonl` parses cleanly with `json.loads()`, contains the expected event types, and never hangs when `permission_mode="ask"` without an interactive handler.

**Graduated Hints:**
- *L1:* "What happens if a consumer reads JSONL over a pipe and you don't call `flush=True` after each line?"
- *L2:* "Serialize each event with `json.dumps(asdict(event))` (or Pydantic `.model_dump_json()`) followed by `\n` and `out.flush()`."
- *L3:* Outline `async for event in agent.run(prompt):` dispatching by `isinstance(event, ...)` in both renderers.

## 5. Deliberate Stress Test
Emit a `ToolEnd` event whose output contains **embedded newlines and quotes** (like `maths.py` source code: `"def add(a, b):\n    return a - b\n"`).
Verify that `render_jsonl` still writes **exactly ONE line** (with `\n` properly JSON-escaped as `\\n`), not two broken lines!

## 6. Common Misconceptions
- **"Just suppress prints with a `--quiet` flag inside the agent."** Clarify: sprinkling `if not quiet: print(...)` everywhere leaks UI into core logic and still breaks whenever a new diagnostic is added.
- **"In headless mode, `ask` should auto-approve so CI doesn't fail."** Dangerous! Fail closed (deny) unless the caller explicitly opts into `--permission-mode workspace` or `unrestricted`.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why must diagnostic messages and warnings go to `stderr` instead of `stdout` when running in JSONL mode?"

**Bridge to Lesson 11:**
> "Now both humans and scripts can run our agent cleanly. Tomorrow morning you reopen the terminal to continue working on `maths.py` — and you also want to try a second approach without losing the first. What should survive a restart, and what must *never* re-run automatically when you resume?"
