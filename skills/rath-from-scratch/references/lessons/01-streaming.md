# Lesson 01 — Streaming Responses

- **Unit:** I. Streaming and Memory
- **Driving question:** Why can I see a reply before it finishes?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-0-first-stream`
- **Fixture:** `assets/fixtures/openai_chat_sse.txt`
- **Reference code (reveal only after attempt):** `docs/dev-notes-0.md`

## Learning Objectives
- Explain the difference between a buffered full response and incremental text **deltas**.
- Print streamed chunks incrementally without trailing newlines and explain why `flush=True` matters.
- Articulate the tradeoff between time-to-first-token (TTFT) and total generation time.

## Prerequisites
- Basic Python functions, loops, and JSON parsing.
- Sandbox created (`sandbox/maths.py` where `add(2, 3)` returns `-1`, `sandbox/test_maths.py` expecting `5`).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show the learner the failing test (`add(2, 3)` returns `-1` instead of `5`). Suppose we ask an LLM for a fix and generation takes 10 seconds. With a normal HTTP request, the terminal stays completely blank for 10 seconds, then prints everything at once. Yet in chat apps, `"Change "` appears almost immediately while the model is still writing `"to return a + b."`.

**Ask and wait:**
> "How can a single HTTP response start displaying `"Change "` before the server has even finished generating the rest of the sentence? And if each chunk arrives over 3 seconds, what does each chunk contain — the whole sentence so far, or only the new characters?"

## 2. Offline Experiment
Have the learner inspect `fixtures/openai_chat_sse.txt` (lines with `"delta": {"content": ...}`).
Run a 5-line Python loop that sleeps `0.5s` between three fragments (`"Change "`, `"return a - b"`, `" to return a + b."`):
1. First with `print(piece, end="")` (buffered — depending on TTY/pipe, output stalls until newline or exit).
2. Then with `print(piece, end="", flush=True)` (immediate incremental output).

## 3. Core Concept & Tradeoff
- **Mental model:** Passing `stream=True` asks the server to hold the HTTP response open and push incremental events containing **deltas** (only newly generated characters).
- **Tradeoff:** Streaming dramatically lowers perceived latency (time-to-first-token), **not** total completion time — and it forces the client to handle partial output, non-text events, and mid-stream interruptions.

## 4. Scoped Implementation Exercise
Ask the learner to write a small script `stream_demo.py` that:
1. Reads lines from `fixtures/openai_chat_sse.txt` (offline mock stream — no API key needed; optional live `httpx` call later).
2. Extracts any `choices[0]["delta"]["content"]` text from `data: {...}` lines.
3. Prints each delta inline with `end=""` and `flush=True`, printing a final newline at the end.

**Acceptance check:** Running `python3 stream_demo.py` prints `Change return a - b to return a + b.` smoothly without crashing on `: keep-alive`, `[DONE]`, or the role-only/usage chunks.

**Graduated Hints:**
- *L1:* "What lines in `openai_chat_sse.txt` do NOT start with `data: ` or are NOT valid JSON?"
- *L2:* "Check `line.startswith('data: ')`, skip `[DONE]`, and guard `choices` and `delta.get('content')`."
- *L3:* Show a 6-line skeleton iterating lines, stripping `"data: "`, loading JSON, checking `choices`, and calling `print(content, end="", flush=True)`.

## 5. Deliberate Stress Test
Ask: *"What happens if you pipe `python3 stream_demo.py | cat` WITHOUT `flush=True` while sleeping 0.5s between chunks?"*
Have them test it! Python switches stdout from line-buffered to block-buffered when piped, so nothing appears until the script exits unless `flush=True` is set.

## 6. Common Misconceptions
- **"Streaming makes the model faster."** Clarify: total generation time is roughly unchanged; only time-to-first-token improves.
- **"Every chunk is one token / one word."** Clarify: a delta can be part of a word, punctuation, whitespace, or multiple words.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "What would your terminal display if each incoming chunk contained the *entire answer so far* instead of just the new delta?"
*(Expected: repeated prefixes like `Change Change return a - b...`.)*

**Bridge to Lesson 02:**
> "Great — the model streamed the fix. Now imagine we send a brand-new follow-up request asking `'What should add(2, 3) return?'` without pasting `maths.py` again. Why does the model suddenly ask `'Which function?'` even though the answer is still sitting right there on our terminal screen?"
