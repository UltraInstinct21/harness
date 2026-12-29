# Lesson 17 — Parallel Tool Calls

- **Unit:** VI. Concurrency and Release
- **Driving question:** Which calls can run together?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-16-parallel-tools`
- **Fixture:** `assets/fixtures/tool_call_fragmented_sse.txt`
- **Reference code (reveal only after attempt):** `src/rath_cli/agent/loop.py` (`_is_parallel_safe`)

## Learning Objectives
- Identify which tool calls are **safe to batch concurrently** (adjacent, read-only, AND auto-allowed by policy without needing interactive approval).
- Explain why a mutating call (`edit_file`) or approval-gated call acts as a **serialization barrier**.
- Bound concurrency with `asyncio.Semaphore` while returning results in **deterministic request order** regardless of completion timing.

## Prerequisites
- Lesson 08 (agent loop) & Lesson 09 (permission policy).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Consider two tool-call sequences emitted in a single assistant turn:
- **Sequence A:** `[read_file("maths.py") (80ms), read_file("test_maths.py") (30ms)]`
- **Sequence B:** `[read_file("maths.py") (80ms), edit_file("maths.py"), read_file("maths.py") (30ms)]`

**Ask and wait:**
> "In Sequence A, if both run concurrently and `test_maths.py` finishes 50ms *earlier* than `maths.py`, which order should their `ToolResult`s be appended to conversation history? And in Sequence B, what goes wrong if we run all `read_file` calls in parallel ahead of `edit_file`?"

## 2. Offline Experiment
Write a tiny 10-line `asyncio` timing test with fake async tools (`read_a` sleeps `0.08s`, `read_b` sleeps `0.03s`):
- Sequential `for` loop: ~110ms.
- `asyncio.gather(read_a(), read_b())`: ~80ms, **AND** `gather` returns `[result_a, result_b]` in input order even though `read_b` finished first!

## 3. Core Concept & Tradeoff
- **Mental model — Contiguous Safe Batches:**
  1. A call is **parallel-eligible** ONLY if `tool.is_read_only` **AND** `policy.resolve_action(...) == "allow"` (a read tool that requires user approval CANNOT join a parallel batch, or two prompts collide!).
  2. Partition the turn's tool list into runs: consecutive parallel-eligible calls form a concurrent batch; every non-eligible call (`edit_file`, `shell`, or any `ask` call) runs **alone, sequentially**, acting as an ordering barrier!
  3. Inside a parallel batch, bound concurrency with `asyncio.Semaphore(max_concurrency)` and collect with `asyncio.gather(...)` so results always enter conversation history in **exact request order**.
- **Tradeoff:** Bounded concurrency prevents file-descriptor/CPU exhaustion when a model requests 30 files at once; one slow read in a batch still gates moving past the barrier to the next mutation.

## 4. Scoped Implementation Exercise
Ask the learner to implement `execute_turn_tools(calls, registry, policy, max_concurrency=4)` in `parallel_exec.py`:
1. `is_parallel_safe(call, registry, policy) -> bool`: checks both `is_read_only` AND `policy.resolve_action(...) == "allow"`.
2. Groups adjacent safe calls into batches; executes each safe batch concurrently via `asyncio.Semaphore` + `asyncio.gather`; executes non-safe calls one-by-one in place.
3. Returns `list[ToolResult]` in the exact order of `calls`.

**Acceptance check (`pytest`):**
- Sequence `[read_1 (80ms), read_2 (30ms)]` completes in `< 100ms` (overlapping!) and returns `[result_1, result_2]` in request order.
- Sequence `[read_1, edit_1, read_2]` guarantees `read_1` finishes before `edit_1` starts, and `edit_1` finishes before `read_2` starts!
- If a read-only tool has policy `"ask"` (e.g., overridden by user config), it does **NOT** run in parallel!
- 10 safe reads with `max_concurrency=3` never exceed 3 active concurrent tasks at once (assert `peak_active <= 3`).

**Graduated Hints:**
- *L1:* "How can you measure `peak_active` in a test? Increment `active += 1`, update `peak = max(peak, active)`, `await asyncio.sleep(...)`, then `active -= 1`."
- *L2:* "Walk `calls` with an index `i`: while `is_parallel_safe(calls[i])`, collect into `batch`; run `batch` with `gather`, otherwise run `calls[i]` alone."
- *L3:* Outline the `while i < len(calls):` batching loop + `async with sem:` helper.

## 5. Deliberate Stress Test
Make `read_2` raise an unexpected error inside a parallel batch `[read_1, read_2, read_3]`.
Verify that `read_1` and `read_3` results are not lost and `read_2` becomes a structured `ToolResult(is_error=True)` at index 1 — keeping all 3 `tool_call_id`s paired!

## 6. Common Misconceptions
- **"Just sort all read-only calls first and run them in parallel, then run writes."** Fatal ordering bug! A read requested *after* an edit must observe the post-edit file. Only group **adjacent** safe calls!
- **"Any read-only tool is automatically parallel-safe."** Not if policy requires an interactive approval prompt for it.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "If the second read finishes 50ms before the first read, which result enters the conversation history first — and why is `is_read_only` alone not enough to decide whether a call can join a parallel batch?"

**Bridge to Lesson 18:**
> "Your coding agent is now fast, safe, persistent, extensible, and editor-ready. Last step: how do you package it so a teammate can install it globally (`uv tool install ...`), save their API keys safely without leaking them into shared dotfiles, and still let CI override keys via environment variables?"
