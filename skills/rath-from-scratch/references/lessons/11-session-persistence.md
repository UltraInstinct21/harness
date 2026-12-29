# Lesson 11 — Session Persistence & Conversation Branching

- **Unit:** IV. Sessions and Configuration
- **Driving question:** What should survive a restart?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-10-session-persistence`
- **Fixture:** `assets/fixtures/session_branches.jsonl`
- **Reference code (reveal only after attempt):** `src/rath_cli/session/jsonl.py`, `src/rath_cli/session/models.py`

## Learning Objectives
- Store conversation history as an **append-only parent-linked JSONL tree** so branching requires zero file copying or mutation.
- Reconstruct the active branch by walking `parent_id` pointers from the selected head back to the root and reversing.
- Safely handle **crash recovery & incomplete tool exchanges** during replay without ever re-executing tools.
- Explain why switching conversation branches does **not** undo workspace file edits.

## Prerequisites
- Lesson 10 completed (event-driven agent).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show the learner `fixtures/session_branches.jsonl`. Point out two things inside it:
1. From `e1` ("Fix add(2, 3)"), the conversation forked into two branches: `main` (which read `maths.py` and proposed `return a + b`) and `check-test-first` (which suggested inspecting `test_maths.py` first).
2. At the tip of `main`, `e5_dangling_calls` requested **two** tool calls (`call_edit_1` and `call_test_2`), `e6_partial_result` saved the result for `call_edit_1`, and then the process crashed before `call_test_2` finished!

**Ask and wait:**
> "Two questions before we write code: (1) If we just read `session_branches.jsonl` from top to bottom and send all entries to the model, what goes wrong? (2) On `main`, `call_edit_1` already ran before the crash while `call_test_2` never finished — when the user resumes `main`, should our harness re-run `call_edit_1`, run `call_test_2`, or omit the incomplete exchange?"

## 2. Offline Experiment
Have the learner inspect all 10 lines of `fixtures/session_branches.jsonl` and trace the `parent_id` chain by hand for:
- `branch="check-test-first"` -> `[e1, e4_test_first]` (2 entries)
- `branch="main"` -> `[e1, e2, e3, e4_fix, e5_dangling_calls, e6_partial_result]` (6 entries, ending in an unmatched `call_test_2`!).

## 3. Core Concept & Tradeoff
- **Mental model:**
  - **Append-only JSONL tree:** Every entry has `id` and `parent_id`. A branch is just a named pointer (`branch_head`) to a tip `entry_id`. Walking `head -> parent -> ... -> None` and reversing recovers the exact linear transcript for that branch.
  - **Atomic tool-exchange replay:** Providers reject an assistant message containing `tool_call` IDs without matching `tool_result`s for *every* ID. During replay, buffer an assistant's tool calls (`pending = {call_edit_1, call_test_2}`) and emit the exchange into restored model history **only when `pending` becomes empty**. Never re-dispatch tools on resume!
- **Tradeoff:** Conversation branches share one filesystem workspace — switching back to `check-test-first` restores the old *messages* without rolling back edits already written to `maths.py`. Also, JSONL files are plaintext and may contain secrets unless redacted before sharing.

## 4. Scoped Implementation Exercise
Ask the learner to build `load_branch_messages(path: Path, branch: str)` in `session_store.py`:
1. Parses `fixtures/session_branches.jsonl` (ignoring any truncated/corrupt final JSON line from a hard crash!).
2. Resolves the latest `branch_head` for `branch`, walks `parent_id` back to root, reverses.
3. Reconstructs valid provider `messages`, buffering tool exchanges until all pending `tool_call_id`s are matched, and dropping any trailing incomplete exchange (`e5_dangling_calls` + `e6_partial_result`).

**Acceptance check (offline `pytest`):**
- `load_branch_messages(..., "check-test-first")` returns `[e1, e4_test_first]`.
- `load_branch_messages(..., "main")` returns `[e1, e2, e3, e4_fix]` — omitting `e5_dangling_calls` and `e6_partial_result`, and executing **zero** tools!

**Graduated Hints:**
- *L1:* "How do you track whether `e5_dangling_calls` is complete when `e6_partial_result` arrives?"
- *L2:* "Keep `pending_ids = {c['id'] for c in tool_calls}` and a `buffered_entries` list; remove each result's `tool_call_id` from `pending_ids`, and flush `buffered_entries` to `restored` only when `not pending_ids`."
- *L3:* Outline the parent walk (`while curr_id is not None: ... chain.reverse()`) and the `pending_ids` buffer loop.

## 5. Deliberate Stress Test
Append a half-written torn line `{"type":"entry","id":"e7","parent_` (simulating power loss mid-write) to a temp copy of `session_branches.jsonl`.
Verify `load_branch_messages` tolerates the torn trailing line instead of losing the entire conversation!

## 6. Common Misconceptions
- **"Switching branches reverts files on disk like `git checkout`."** Clarify: session history and git/workspace state are orthogonal unless explicitly snapshotted.
- **"Resume should automatically re-execute the missing tool call."** Dangerous! Side effects (`edit_file`, `shell`) might duplicate work or run stale commands on changed files. Always reconstruct messages without re-running tools.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "An assistant turn requested two edits. Only one tool result was saved before the laptop died. When you reopen the session, how many edits should `resume` execute — and what should the user check on disk?"

**Bridge to Lesson 12:**
> "Our branch tree can now record hundreds of turns across days. Eventually that branch grows past the model's context window (say, 128k tokens or a local model's 8k window). If we just chop off the oldest messages, we lose the original task requirements. How do we fit a long conversation into a fixed context window without breaking the agent?"
