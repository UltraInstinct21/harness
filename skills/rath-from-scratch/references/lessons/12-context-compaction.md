# Lesson 12 — Context Windows and Compaction

- **Unit:** IV. Sessions and Configuration
- **Driving question:** What fits in the next request?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-11-context-compaction`
- **Reference code (reveal only after attempt):** `src/rath_cli/context.py` (`ContextBuilder`, `ContextUsage`, `summarize`)

## Learning Objectives
- Compute the **available input budget** by subtracting reserved output tokens and fixed overhead (system prompt + tool schemas) from the model's context window.
- Trigger proactive **compaction** above a threshold (e.g., 85% -> target 65%) while keeping recent turns intact and preserving the full original history on disk.
- Enforce the **`size < used` monotonicity guard** so a verbose summary is never accepted if it costs *more* tokens than the messages it replaces.

## Prerequisites
- Lesson 11 completed (persistent conversation history).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Give the learner concrete numbers:
- Model context window: **1,024 tokens**
- Reserved for the model's reply (`max_output_tokens`): **192 tokens**
- Current request (system prompt + tools + 6 messages about `maths.py`): **730 tokens**
- Compaction threshold: **85%** of available input budget

**Ask and wait:**
> "First: how many tokens are actually available for input, and does our 730-token request fit? Second: why does Rath STILL compact at 730 tokens instead of waiting until 833 tokens? And third: what happens if someone sets `max_output_tokens = 1000` on this 1,024-token model?"

## 2. Offline Experiment
Have the learner compute the numbers:
- Available input budget = `1024 - 192 = 832` tokens.
- `730 / 832 = 87.7%` (> 85% threshold!) — it fits *now*, but leaves almost no room for the next tool output!
- With `max_output_tokens = 1000`, available input is only `24` tokens — smaller than even the system prompt + user question, so compaction **cannot** solve it and the harness must fail locally with a clear `ContextError` instead of burning an API call.

## 3. Core Concept & Tradeoff
- **Mental model:** `ContextBuilder` runs before every model turn:
  1. Estimate tokens for fixed overhead (system prompt + active skills + tool definitions) + history.
  2. Subtract `max_output_tokens` from `context_window` to get `input_budget`.
  3. If `used > threshold * input_budget`: split history into `[older_messages]` + `[recent_tail]` (never splitting a tool call from its tool result!), summarize `older_messages` into a compact summary message, and **accept the summary ONLY IF `new_size < used` AND `new_size <= input_budget`**.
  4. Never overwrite the saved session branch on disk — compaction only changes the *projection* sent to the model.
- **Tradeoff:** Summarization saves tokens and preserves high-level decisions, but granular evidence buried in old tool logs can vanish from the model's view (users can always inspect full history on disk).

## 4. Scoped Implementation Exercise
Ask the learner to build `ContextBuilder` in `context_builder.py` (using a simple deterministic offline token estimator like `max(1, len(text) // 4)`):
1. Computes `input_budget = context_window - max_output_tokens`.
2. Raises `ContextError` if fixed overhead + newest user turn cannot fit even after compaction.
3. When `used > int(input_budget * 0.85)`, summarizes older turns into a single `[Summary of earlier turns]` block while keeping the latest turn intact, checking `new_size < used`.

**Acceptance check (offline `pytest`):**
- Under 85% -> returns messages unmodified.
- Above 85% (e.g., long noisy `read_file` log in turn 1 + short recent turn 4) -> compacts turn 1–2, preserves turn 4 verbatim, `new_size < used <= input_budget`.
- Over-reserved output (`max_output_tokens = 1000` on `1024` window) -> raises `ContextError` locally.

**Graduated Hints:**
- *L1:* "What happens if your split point lands *between* an assistant `tool_call` message and its `tool_result` message?"
- *L2:* "Keep whole exchanges together when choosing the split index, and check `if new_tokens < old_tokens:` before adopting the summary."
- *L3:* Outline `build(system_prompt, messages)` computing `input_budget`, checking threshold, summarizing prefix, verifying `new_size < used`, and raising `ContextError` if still over `input_budget`.

## 5. Deliberate Stress Test
Pass a **bad summarizer** whose summary is *longer* than the 2 short messages it replaced (e.g., 40 tokens of messages -> 85-token summary).
Verify their `new_size < used` guard **rejects** the bloated summary! Also test an unknown `context_window=None` (automatic compaction should pause rather than guess wildly).

## 6. Common Misconceptions
- **"Just drop the oldest messages (`messages[-10:]`)."** Breaks when `messages[-10]` is an orphaned `tool_result` (providers return `400 Bad Request`!) and loses early constraints.
- **"A summary is always smaller than the original messages."** Not for tiny exchanges! Always enforce `new_size < used`.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why can reserving 1,000 output tokens on a 1,024-token model leave you with *no answer at all* — and why must compaction never split a tool call from its tool result?"

**Bridge to Lesson 13:**
> "Our agent can now run long, persistent sessions cleanly. Now imagine you clone an unfamiliar GitHub repo containing `.rath.toml`. Your personal config says `permissions.mode = 'ask'`, while the repo's `.rath.toml` says `permissions.mode = 'unrestricted'` and `budget.max_turns = 8`. Which settings should win?"
