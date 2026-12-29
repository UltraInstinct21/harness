# Lesson 02 — Conversation History

- **Unit:** I. Streaming and Memory
- **Driving question:** Why did it forget the function?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-1-multi-turn-loop`
- **Reference code (reveal only after attempt):** `docs/dev-notes-1.md`

## Learning Objectives
- Explain why chat completion APIs are stateless and why the **harness** owns conversation memory.
- Implement a multi-turn message list (`role` + `content`) that appends completed turns atomically.
- Roll back an unanswered user message (or interrupted reply) on failure so retries never corrupt history.

## Prerequisites
- Lesson 01 completed (incremental streaming output).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Turn 1 sent `def add(a, b): return a - b` and the model replied `Change return a - b to return a + b.` That reply is still visible in the terminal.
On Turn 2, our program sends `[{"role": "user", "content": "What should add(2, 3) return?"}]`.

**Ask and wait:**
> "The terminal clearly shows the function right above our cursor. What will the model reply to Turn 2, and why?"

## 2. Offline Experiment
Write a tiny fake `mock_model(messages)` function that checks whether `"def add"` appears anywhere in `messages`:
- If yes, it yields `"With return a + b, add(2, 3) returns 5."`
- If no, it yields `"Which function are you referring to?"`
Have the learner call it with only Turn 2, then with `[user_1, assistant_1, user_2]`, observing the difference.

## 3. Core Concept & Tradeoff
- **Mental model:** Standard chat HTTP endpoints are **stateless**. Memory is an illusion maintained by the harness resending the ordered `messages` transcript on every request.
- **Atomic turn invariant:** Append the user message before sending; collect streamed deltas into a buffer; append the assistant message **only after the stream finishes cleanly**. If the request times out or is cancelled mid-stream, pop the unanswered user message (`messages.pop()`) so the history never ends with a dangling prompt or half-written assistant guess.
- **Tradeoff:** Resending full history gives crisp follow-ups, but input token cost grows every turn and everything vanishes when the process exits.

## 4. Scoped Implementation Exercise
Ask the learner to build a `ChatSession` class (or loop) in `chat_loop.py` using an injectable `stream_fn(messages)` callable:
1. Maintains `self.messages: list[dict[str, str]]`.
2. `send(user_text)`: appends `{"role": "user", "content": user_text}`, streams pieces while printing and buffering them, and on clean completion appends `{"role": "assistant", "content": full_text}`.
3. If `stream_fn` raises `TimeoutError` or `KeyboardInterrupt` mid-stream, rolls back the unanswered user message and does **not** store the partial assistant output.

**Acceptance check:** Write 2 quick `pytest` tests:
- Two successful turns leave 4 messages (`user, assistant, user, assistant`) and Turn 2 receives Turn 1's context.
- A simulated `TimeoutError` halfway through Turn 2 leaves `messages` with length 2 (only Turn 1 intact).

**Graduated Hints:**
- *L1:* "If `stream_fn` fails after yielding 2 words, what currently sits at the end of `self.messages`?"
- *L2:* "Wrap streaming in `try / except`: only append the assistant message after the loop completes; in `except`, call `self.messages.pop()` and re-raise or report cleanly."
- *L3:* Show a 10-line `try ... except (TimeoutError, KeyboardInterrupt): self.messages.pop(); raise` outline.

## 5. Deliberate Stress Test
Ask: *"What if `stream_fn` yields nothing at all (an empty reply) without raising? Or what if the user sends Turn 2 twice after a timeout?"*
Verify their rollback prevents duplicate consecutive `user` messages (which strict providers like Anthropic reject!).

## 6. Common Misconceptions
- **"The server remembers my session via API key."** Clarify: Chat Completions / Messages APIs only know what is inside the current `messages` array.
- **"Saving a partial interrupted reply is helpful context."** Clarify: it misleads the model into treating a cut-off guess as a finished commitment; keep partial text on screen for the human, but keep canonical history clean.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why should we avoid saving a half-written assistant reply into `messages` when the user presses Ctrl+C mid-stream?"

**Bridge to Lesson 03:**
> "Our chat loop handles timeouts — in theory. But right now, if a live provider sends a weird chunk that crashes our script before the first word, how can we reliably reproduce and fix that bug without burning API calls and hoping it happens again?"
