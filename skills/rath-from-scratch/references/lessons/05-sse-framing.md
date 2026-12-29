# Lesson 05 — Server-Sent Events (SSE Framing)

- **Unit:** II. Reliable Model Clients
- **Driving question:** What if a read ends halfway through an event?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-4-sse-cancellation-tests`
- **Fixture:** `assets/fixtures/openai_chat_sse.txt`
- **Reference code (reveal only after attempt):** `src/rath_cli/sse.py` (`SSEParser`, `SSEEvent`), `docs/dev-notes-4.md`

## Learning Objectives
- Explain why TCP/HTTP chunks do **not** align with SSE event boundaries or line endings.
- Build a stateful WHATWG-compliant `SSEParser` handling arbitrary byte splits, multi-line `data:` fields, comments (`:`), `event:` names, and split `\r\n`.
- Distinguish normal stream termination from an abrupt mid-event network cutoff.

## Prerequisites
- Lesson 04 completed (async generators + `aclosing`).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show the learner one event split across two HTTP chunks:
- Chunk 1: `b'data: {"choices":[{"delta":{"content":"re'`
- Chunk 2: `b'turn a + b"}}]}\r'`
- Chunk 3: `b'\n\r\n'`

**Ask and wait:**
> "If our code calls `chunk.decode().splitlines()` on each network read independently, what happens to the JSON in Chunks 1 & 2 — AND how many line endings does Chunk 2 (`\r`) followed by Chunk 3 (`\n\r\n`) accidentally look like?"

## 2. Offline Experiment
Take `fixtures/openai_chat_sse.txt`, replace `\n` with `\r\n`, and slice it into absurdly hostile chunk sizes: **1 byte at a time**, **3 bytes at a time**, and **17 bytes at a time**.
Show how a naive per-chunk parser completely explodes on 3-byte chunks while the wire payload is 100% valid HTTP/SSE.

## 3. Core Concept & Tradeoff
- **Mental model:** Network reads are an arbitrary byte stream; **delimiters** (blank lines `\n\n` or `\r\n\r\n`) define SSE events, never chunk boundaries.
- **Key WHATWG SSE rules:**
  1. Keep an unfinished text buffer across `feed(chunk)` calls.
  2. If a buffer ends with a bare `\r`, **wait** (`break`) for the next chunk to see whether `\n` follows — otherwise `\r` + `\n` splits into two newlines and prematurely dispatches an empty event!
  3. Collect `event:` and `data:` lines (stripping at most **one** optional leading space after `:`); ignore comment lines starting with `:`.
  4. On an empty line, join collected `data:` lines with `\n`, dispatch an `SSEEvent(event, data)`, and reset buffers.
- **Tradeoff:** Stateful buffering adds subtle edge cases (UTF-8 multi-byte characters split across chunks — use `codecs.getincrementaldecoder("utf-8")()` — and cancellation cleanup), so split-boundary property tests are essential.

## 4. Scoped Implementation Exercise
Ask the learner to implement `SSEEvent(event: str, data: str)` and `SSEParser` in `sse.py`:
- `feed(text: str) -> list[SSEEvent]` (core text framing)
- `finish() -> list[SSEEvent]` (flushes any trailing buffered line without inventing fake events)
- An optional `feed_bytes(chunk: bytes) -> list[SSEEvent]` method (or outer byte-stream helper) using `codecs.getincrementaldecoder("utf-8")()` so raw HTTP byte chunks decode safely before calling `feed(text)`.
- Handles `\n`, `\r\n`, `\r`, split `\r`+`\n` across chunks, `: comment` lines, `event:` names (default `"message"`), and multiple `data:` lines per event.

**Acceptance check:** Write a parameterized `pytest` test that feeds `fixtures/openai_chat_sse.txt` (both LF and CRLF variants) in chunk sizes `[1, 2, 3, 5, 13, 64, 10000]` and asserts **every chunk size produces the exact same list of `SSEEvent`s**.

**Graduated Hints:**
- *L1:* "When scanning `self._buffer` for line endings, why is `split('\n')` alone not enough if the server sends `\r\n`?"
- *L2:* "Find the earliest `\r` or `\n`. If it's `\r` at the very last character of `self._buffer`, stop looping and keep it buffered until the next `feed()` call!"
- *L3:* Sketch the `while True:` scan loop over `self._buffer` handling `\r\n`, trailing `\r`, and `\n`, passing complete lines to `_process_line(line)`.

## 5. Deliberate Stress Test
Throw TWO hostile inputs at their `SSEParser`:
1. **Split UTF-8 emoji or em-dash** (`"return a + b — fixed".encode("utf-8")`) cut right in the middle of the 3-byte UTF-8 sequence `b"\xe2\x80\x94"`. *(Teaches incremental UTF-8 decoding!)*
2. **Data value starting with spaces:** `data:   indented\n\n` (3 spaces after `:`). Per WHATWG spec, strip **at most ONE** space after `:`, leaving `"  indented"` intact!

## 6. Common Misconceptions
- **"`line.split(':', 1)[1].strip()` is fine for `data:`."** No! `.strip()` destroys leading indentation in streamed code or whitespace deltas. Strip at most one leading space!
- **"EOF means the model finished normally."** Clarify: a dropped Wi-Fi connection also causes EOF; only a protocol finish signal (`finish_reason` / `message_stop` / `[DONE]`) proves a clean completion.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why does a keep-alive comment like `: keep-alive` appear in SSE streams, and should it ever emit an event or change the displayed answer?"

**Bridge to Lesson 06:**
> "Our SSE framing is now rock-solid across any chunk boundary. So we swap our config from OpenAI to Anthropic, run our agent on `maths.py`, the HTTP request returns `200 OK`, SSE events flow in... and the terminal stays completely blank. Why?"
