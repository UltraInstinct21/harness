# Lesson 04 — Separating the Client and CLI

- **Unit:** II. Reliable Model Clients
- **Driving question:** Why take printing out of the client?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-3-library-vs-cli`
- **Fixture:** `assets/fixtures/openai_chat_sse.txt`
- **Reference code (reveal only after attempt):** `docs/dev-notes-3.md`

## Learning Objectives
- Explain why an agent/model client must **yield data** rather than call `print()`.
- Write a Python **async generator** (`async def ... yield`) consumed via `async for`.
- Use `contextlib.aclosing` (and `try/finally`) so early `break` releases underlying streams promptly.

## Prerequisites
- Lesson 03 completed (`parse_sse_data_line` working offline).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Suppose we want to verify our client end-to-end in a test, and later plug the same client into a TUI and a JSON script. Right now `stream_reply()` calls `print("Assistant: ", end="")` and `print(piece, end="", flush=True)`.

**Ask and wait:**
> "Why not simply change `stream_reply()` to collect all chunks and `return full_text` as a single string? What would break if we did that — and what Python construct lets us return values *one at a time* without printing?"

## 2. Offline Experiment
Write a tiny 6-line async generator `fake_stream()` with a `try ... finally: closed = True` block, and consume it in two ways:
1. A CLI consumer that prints `"Assistant: "` once, then prints each yielded chunk.
2. A test consumer that runs `chunks = [c async for c in fake_stream()]` and asserts `"".join(chunks)`.
Then add an early `break` after the first chunk *without* `aclosing()` vs *with* `async with aclosing(gen):` and inspect when `closed` flips to `True`!

## 3. Core Concept & Tradeoff
- **Mental model:** The **client** owns transport + parsing and yields values (`AsyncIterator[str]`). The **consumer** (CLI, TUI, test, script) owns presentation (`"Assistant: "`, colors, JSONL, assertions).
- **Cleanup invariant:** If a caller breaks out of `async for` early, Python may delay running the generator's `finally` block until garbage collection unless wrapped in `contextlib.aclosing(...)`.
- **Tradeoff:** Async generators compose cleanly, but callers must remember lifecycle cleanup (`aclosing`) whenever they stop reading early.

## 4. Scoped Implementation Exercise
Ask the learner to build `LLMClient` in `client.py` accepting an injectable async line source (so it runs 100% offline with `fixtures/openai_chat_sse.txt`):
1. `async def stream_text(self, messages) -> AsyncIterator[str]:` yields only parsed text strings, never calls `print()`, and marks/closes its stream inside `finally`.
2. Build two consumers in `test_client.py`:
   - A test consumer joining yielded chunks and asserting exact text `"Change return a - b to return a + b."`.
   - A mock CLI formatter adding `"Assistant: "` prefix **outside** the client.

**Graduated Hints:**
- *L1:* "Where should `print('Assistant: ', end='')` live — inside `stream_text` or in the caller?"
- *L2:* "Use `async for raw_line in source:` and `if piece is not None: yield piece`, wrapped in `try / finally`."
- *L3:* Show a 7-line `async def stream_text(...)` with `try: async for ... yield` and `finally: await source.aclose()`.

## 5. Deliberate Stress Test
Write a test where the consumer reads **only 1 chunk** and executes `break`, wrapped in `async with aclosing(client.stream_text(...)) as stream:`.
Assert that `source.closed is True` immediately after the `async with` block exits!
*(If they don't have `pytest-asyncio`, they can use `asyncio.run(...)` inside standard `pytest` tests.)*

## 6. Common Misconceptions
- **"Returning a `list[str]` is the same as yielding."** Clarify: building a list waits for the entire stream to finish, destroying Lesson 01's live streaming.
- **"`finally` always runs immediately when I `break` out of `async for`."** Clarify: Python async generators only finalize immediately if explicitly closed (`aclosing` / `await gen.aclose()`).

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "If you want every terminal reply to start with `Rath> `, where should that prefix be added — inside `LLMClient.stream_text()` or in the CLI consumer? What goes wrong if you put it in the wrong place?"

**Bridge to Lesson 05:**
> "Our client cleanly yields text when given complete lines. Now what happens in the real world when TCP splits a single Server-Sent Event right down the middle of a JSON string — or splits `\r\n` across two network reads?"
