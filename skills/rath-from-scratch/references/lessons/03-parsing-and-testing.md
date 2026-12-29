# Lesson 03 — Parsing and Offline Tests

- **Unit:** II. Reliable Model Clients
- **Driving question:** Can we reproduce a broken reply offline?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-2-pure-parser-tests`
- **Fixture:** `assets/fixtures/openai_chat_sse.txt`
- **Reference code (reveal only after attempt):** `docs/dev-notes-2.md`

## Learning Objectives
- Separate **pure data parsing** (input string -> output value) from network I/O and terminal printing.
- Capture real provider edge cases as deterministic **fixtures** in unit tests.
- Explain what pure parser tests *do* and *do not* prove.

## Prerequisites
- Lessons 01–02 completed.

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show the learner three real lines from `fixtures/openai_chat_sse.txt`:
1. `data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}`
2. `data: {"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":12}}`
3. `data: {"choices":[{"index":0,"delta":{"content":"return a + b"}}]}`

Suppose our script does `json.loads(payload)["choices"][0]["delta"]["content"]`.

**Ask and wait:**
> "Which of those three lines crash that expression, and which exact Python exception does each one raise? Look closely before running anything."

## 2. Offline Experiment
Have the learner evaluate that naive one-liner against all 3 lines in Python (`KeyError: 'content'` on line 1, `IndexError: list index out of range` on line 2, `"return a + b"` on line 3). Notice how we just reproduced two real production crashes in 5 milliseconds with zero network calls and zero API keys!

## 3. Core Concept & Tradeoff
- **Mental model:** Pull parsing into a **pure function** (`parse_data_line(line: str) -> str | None`) with zero network calls, zero `print()`, and zero global state. Save surprising real-world lines as permanent test fixtures.
- **Tradeoff:** Silently returning `None` on malformed JSON keeps an early prototype alive, but can hide genuine corruption in production. Later (Lesson 06), typed provider adapters distinguish expected empty/metadata events from hard protocol errors.

## 4. Scoped Implementation Exercise
Ask the learner to create `parser.py` and `test_parser.py`:
1. Implement `parse_sse_data_line(line: str) -> str | None`:
   - Ignores blank lines, comments (`: keep-alive`), and `data: [DONE]`.
   - Returns `None` for role-only chunks (`delta` without `content`), empty `choices` (usage-only chunks), or `content: null`.
   - Returns the exact string when `content` is a non-empty string.
2. Write `pytest` tests covering:
   - Text delta (`"return a + b"`)
   - Role-only chunk (`None`)
   - Empty `choices` usage chunk (`None`)
   - Keepalive comment & `[DONE]` (`None`)
   - Malformed JSON line (decide & assert explicit behavior!)
   - Replaying every line of `fixtures/openai_chat_sse.txt` joins to `"Change return a - b to return a + b."`.

**Graduated Hints:**
- *L1:* "What happens if `delta.get('content')` is `""` (empty string) vs `None` vs missing?"
- *L2:* "Check `if not choices:` before indexing `choices[0]`, and check `isinstance(content, str)`."
- *L3:* Provide a 5-line structure checking prefix `"data:"`, `[DONE]`, `json.loads`, `choices`, and `delta.get("content")`.

## 5. Deliberate Stress Test
Feed `data: {"choices":[{"index":0,"delta":{"content":"   "}}]}` (meaningful Python indentation whitespace!).
Ask: *"Does your parser accidentally strip or skip spaces-only chunks via `if content.strip():`?"*
In a coding agent, stripping whitespace deltas destroys Python indentation! Check that `"   "` is preserved verbatim.

## 6. Common Misconceptions
- **"Whitespace-only deltas are useless and should be stripped."** Fatal bug for coding agents emitting indented Python!
- **"100% unit test coverage on the parser means our streaming client is bug-free."** Pure tests never test sockets, buffering, or cleanup.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Does a passing pure-parser test suite prove that cancelling a request mid-stream closes its HTTP socket? Why or why not?"

**Bridge to Lesson 04:**
> "Our parser is now testable offline. Next we want a test that verifies the *client* returns `'Change return a - b to return a + b.'` — but right now the client calls `print()` directly, mixing prompts and status messages into stdout. How do we make the client usable by both a terminal and a silent test?"
