# Lesson 06 — Provider Adapters

- **Unit:** II. Reliable Model Clients
- **Driving question:** Why did switching models break the display?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-5-provider-abstraction`
- **Fixtures:** `assets/fixtures/openai_chat_sse.txt`, `assets/fixtures/anthropic_messages_sse.txt`
- **Reference code (reveal only after attempt):** `src/rath_cli/provider/base.py`, `openai.py`, `anthropic.py`

## Learning Objectives
- Compare OpenAI and Anthropic wire formats for identical semantic events (text delta, usage, completion).
- Translate vendor-specific payloads **once, at the provider boundary** into shared typed `StreamEvent`s.
- Define a Python `Protocol` (`ModelProvider`) and write provider **contract tests** that verify equivalent semantics across adapters.

## Prerequisites
- Lesson 05 completed (`SSEParser` framing events cleanly).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show two real event payloads side by side (from our two fixtures):
```json
{"choices":[{"index":0,"delta":{"content":"return a - b"}}]}
{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"return a - b"}}
```

**Ask and wait:**
> "Our Lesson 04 renderer reads `choices[0].delta.content`. What does it display when given the second payload — and if we 'fix' it by adding an `if provider == 'anthropic':` branch inside the terminal renderer, what happens the day we add a headless CLI, a TUI, and a third provider?"

## 2. Offline Experiment
Feed both `fixtures/openai_chat_sse.txt` and `fixtures/anthropic_messages_sse.txt` through the learner's `SSEParser`. Print the raw `(event.event, event.data)` pairs side by side so they see the exact structural differences in:
1. Where text lives (`choices[0].delta.content` vs `delta.text`).
2. Where token usage lives (final chunk with empty `choices` vs split across `message_start` `input_tokens` and `message_delta` `output_tokens`!).
3. How completion is signaled (`finish_reason: "stop"` arrives one chunk *before* `usage` and `[DONE]` in OpenAI, vs `stop_reason: "end_turn"` in `message_delta` followed by `message_stop` in Anthropic).

## 3. Core Concept & Tradeoff
- **Mental model:** Introduce a small set of provider-agnostic domain events (`TextDeltaEvent`, `UsageEvent`, `MessageEndEvent`) and a `ModelProvider` **Protocol** (structural interface: any class implementing `stream(request) -> AsyncIterator[StreamEvent]` qualifies, with zero inheritance coupling). Each adapter translates its messy wire format at the edge, **once**.
- **Tradeoff:** If you only ever use one provider and one UI, direct field lookup is simpler. A shared event schema + Protocol earns its keep the moment multiple consumers (TUI, headless, tests) or multiple providers exist. Provider-specific quirks (like Anthropic's split usage) still require deliberate mapping and contract tests.

## 4. Scoped Implementation Exercise
Ask the learner to build:
1. Shared event dataclasses (frozen!) in `events.py`: `TextDeltaEvent(text: str)`, `UsageEvent(input_tokens: int, output_tokens: int)`, `MessageEndEvent(stop_reason: str)`.
2. `ModelProvider(Protocol)` in `provider_base.py`.
3. Two normalizers/adapters (`OpenAINormalizer` and `AnthropicNormalizer`) that feed `SSEEvent`s from `fixtures/openai_chat_sse.txt` and `fixtures/anthropic_messages_sse.txt` and emit the **exact same normalized sequence** of `StreamEvent`s!
4. One **contract test** parameterized over both adapters asserting:
   - Joined `TextDeltaEvent.text` == `"Change return a - b to return a + b."`
   - Total `input_tokens == 42` and `output_tokens == 12`
   - Ends with a normalized `MessageEndEvent(stop_reason="stop")`.

**Graduated Hints:**
- *L1:* "Notice two ordering quirks in the fixtures: Anthropic splits `input_tokens` (`message_start`) from `output_tokens` (`message_delta`), while OpenAI sends `finish_reason: 'stop'` one chunk *before* `usage` and `[DONE]`. How do you keep both adapters ending cleanly with `[..., UsageEvent, MessageEndEvent]`?"
- *L2:* "Buffer `self._input_tokens` on `AnthropicNormalizer` until `message_delta`, and buffer `self._stop_reason` on `OpenAINormalizer` until `[DONE]` (or `finish()`) so `MessageEndEvent` is emitted after `UsageEvent`."
- *L3:* Outline the two `feed(sse_event) -> list[StreamEvent]` methods and the `Protocol` definition.

## 5. Deliberate Stress Test
Ask: *"What if Anthropic sends `stop_reason: "end_turn"` while OpenAI sends `finish_reason: "stop"`? Does your consumer have to check `if reason in ('stop', 'end_turn')`?"*
Have them normalize stop reasons inside each adapter (`"end_turn"` -> `"stop"`, `"tool_use"` -> `"tool_calls"`) so downstream code never sees vendor vocabulary!

## 6. Common Misconceptions
- **"Checking that both adapters produce the same text proves they are interchangeable."** No! Usage, stop reasons, errors, and tool calls also differ and need contract tests.
- **"Protocols require subclassing (`class MyProvider(ModelProvider)`)."** Clarify: Python `typing.Protocol` uses structural subtyping (static duck typing), which makes fake test providers effortless.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Suppose a third provider sends text under `{"piece": "return a + b"}`. Which files in your harness need to change, and which files stay completely untouched?"

**Optional Live Checkpoint:** If the learner wants to watch their own normalizer stream from a real or free local (`llama.cpp`) LLM right now, follow Checkpoint A in [references/live-provider-bridge.md](../live-provider-bridge.md).

**Bridge to Lesson 07:**
> "So far we manually pasted `maths.py` into our prompt. Remove the code from the prompt and just say `'Fix add(2, 3) in maths.py'`. The model can *type* the filename `maths.py`, but it has zero access to our hard drive. How can it ask our program to read the file?"
