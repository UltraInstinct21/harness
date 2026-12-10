export interface DeepDiveTable {
  headers: string[];
  rows: string[][];
}

export interface DeepDiveCallout {
  kind: "note" | "trap" | "invariant";
  title: string;
  body: string;
}

export interface DeepDiveCodeSnippet {
  title: string;
  language: "python" | "text";
  code: string;
}

export interface DeepDiveSection {
  id: string;
  heading: string;
  paragraphs: string[];
  bullets?: string[];
  table?: DeepDiveTable;
  code?: DeepDiveCodeSnippet;
  callout?: DeepDiveCallout;
}

export interface DeepDiveChapter {
  id: string;
  title: string;
  subtitle: string;
  readingTime: string;
  sourceFiles: string[];
  lead: string;
  sections: DeepDiveSection[];
}

export const DEEP_DIVES: DeepDiveChapter[] = [
  {
    id: "four-granularities",
    title: "The four granularities of LLM streaming",
    subtitle:
      "Why TCP chunks, UTF-8 text fragments, SSE events, and JSON token deltas are four distinct boundaries that must never be conflated.",
    readingTime: "8 min read",
    sourceFiles: ["src/harness/sse.py", "src/harness/client.py"],
    lead: "Early prototypes often treat response.aiter_lines() as a direct token stream. That illusion holds on happy paths and collapses the moment a multi-byte UTF-8 character splits across TCP segments, a provider emits multi-line data fields, or a server sends HTTP-200 error frames.",
    sections: [
      {
        id: "four-boundaries",
        heading: "Separating transport bytes from semantic tokens",
        paragraphs: [
          "Between an LLM inference engine generating a token and a terminal printing a glyph, data crosses four independent framing boundaries. Each boundary exists at a different layer of the network and protocol stack, and none of them align one-to-one.",
          "Stage 2 intentionally splits the codebase along these boundaries: httpx handles layers 1 and 2, src/harness/sse.py handles layer 3, and src/harness/client.py handles layer 4.",
        ],
        table: {
          headers: ["Layer", "Unit", "Owned By", "What can split or vary"],
          rows: [
            [
              "1. Transport",
              "TCP segments / HTTP chunked transfer frames",
              "OS socket + httpcore",
              "Arbitrary byte counts; can slice right through a 4-byte UTF-8 emoji or a 2-byte CRLF terminator.",
            ],
            [
              "2. Decoded text",
              "Incremental UTF-8 str fragments",
              "httpx response.aiter_text()",
              "Decompresses gzip/brotli/zstd and runs an incremental UTF-8 TextDecoder so incomplete multi-byte code points wait for the next packet.",
            ],
            [
              "3. SSE framing",
              "Lines and blank-line-delimited SSEEvent records",
              "src/harness/sse.py (SSEParser)",
              "Comments (: keepalive), optional space after ':', multi-line data: joining, LF / CRLF / CR endings, event/id/retry metadata.",
            ],
            [
              "4. Provider payload",
              "JSON object -> (content_delta, finished)",
              "src/harness/client.py (parse_stream_payload)",
              "Role-only opening frames, empty deltas, finish_reason, usage-only trailing frames (choices: []), [DONE], or mid-stream error objects.",
            ],
          ],
        },
      },
      {
        id: "why-aiter-text",
        heading: "Why Stage 2 replaced aiter_lines() with aiter_text()",
        paragraphs: [
          "In Stage 0, Stage 1, and Stage 2a, client.py iterated over response.aiter_lines(). That convenience method hides line-ending normalization and immediately couples the HTTP layer to single-line parsing.",
          "Switching to response.aiter_text() inside LLMClient.stream() solves two problems simultaneously. First, httpx still handles Content-Encoding decompression and stateful UTF-8 decoding (preventing UnicodeDecodeError when a 4-byte emoji is split across two network packets). Second, feeding arbitrary str fragments into SSEParser makes the SSE state machine completely independent of httpx, testable with pure Python strings, and compliant with WHATWG multi-line event rules.",
        ],
        code: {
          title: "Layer composition in src/harness/client.py (lines 141 to 153)",
          language: "python",
          code: `response.raise_for_status()
async with aclosing(iter_sse_events(response.aiter_text())) as events:
    async for event in events:
        if event.data.strip() == "[DONE]":
            completed = True
            break

        content, finished = parse_stream_payload(event.data)
        if finished:
            completed = True
        if content is not None:
            yield content`,
        },
      },
      {
        id: "dual-completion-signals",
        heading: "Why completion tracks both finish_reason and [DONE]",
        paragraphs: [
          "OpenAI-compatible providers do not agree on a single end-of-stream ritual. Some send a chunk with finish_reason='stop', followed by a trailing usage chunk with choices=[], followed by data: [DONE]. Others omit [DONE] after finish_reason, or terminate with [DONE] after a null finish_reason.",
          "LLMClient.stream() tracks a boolean completed flag that flips to True on either finish_reason is not None or event.data.strip() == '[DONE]'. Once the HTTP context manager exits, checking if not completed raises StreamError('Stream ended unexpectedly before completion.'), turning silent TCP truncation into an explicit failure.",
        ],
        callout: {
          kind: "invariant",
          title: "Layer boundary rule",
          body: "src/harness/sse.py never imports json and never checks for '[DONE]'. That boundary guarantees Anthropic Messages API streams (which use 'event: content_block_delta' and 'event: message_stop' with no '[DONE]' sentinel) can reuse sse.py verbatim in Stage 3.",
        },
      },
    ],
  },
  {
    id: "sse-state-machine",
    title: "Inside SSEParser: building a WHATWG wire state machine",
    subtitle:
      "Line-ending buffering, the trailing carriage-return invariant, field parsing rules, slotted memory layout, and exact spec divergences.",
    readingTime: "10 min read",
    sourceFiles: ["src/harness/sse.py", "tests/test_sse.py"],
    lead: "Server-Sent Events looks deceptively simple until a network packet splits a CRLF sequence in half. Every line in src/harness/sse.py exists to enforce a concrete framing invariant across arbitrary chunk boundaries.",
    sections: [
      {
        id: "trailing-cr-invariant",
        heading: "The trailing '\\r' hold-back invariant",
        paragraphs: [
          "According to the WHATWG EventSource specification, a line can end in LF ('\\n'), CRLF ('\\r\\n'), or bare CR ('\\r'). Suppose a server transmits 'data: hello\\r\\n\\r\\n', and TCP splits it right between '\\r' and '\\n': chunk 1 is 'data: hello\\r' and chunk 2 is '\\n\\r\\n'.",
          "If the parser eagerly treated the trailing '\\r' in chunk 1 as a complete line terminator, then when chunk 2 arrived, its leading '\\n' would be parsed as an empty line (''), falsely dispatching an event mid-frame or swallowing the real blank line. SSEParser avoids this completely with one guard: if the earliest '\\r' sits at the very last index of self._buffer (cr_idx == len(self._buffer) - 1), feed() breaks out of the loop and holds '\\r' until the next chunk arrives.",
        ],
        code: {
          title: "Chunk-safe line extraction in src/harness/sse.py (lines 28 to 47)",
          language: "python",
          code: `while True:
    nl_idx = self._buffer.find("\\n")
    cr_idx = self._buffer.find("\\r")

    if cr_idx != -1 and (nl_idx == -1 or cr_idx < nl_idx):
        # Hold back a trailing '\\r' in case the next chunk starts with '\\n'.
        if cr_idx == len(self._buffer) - 1:
            break
        line = self._buffer[:cr_idx]
        if self._buffer[cr_idx + 1] == "\\n":
            self._buffer = self._buffer[cr_idx + 2 :]
        else:
            self._buffer = self._buffer[cr_idx + 1 :]
    elif nl_idx != -1:
        line = self._buffer[:nl_idx]
        self._buffer = self._buffer[nl_idx + 1 :]
    else:
        break`,
        },
        table: {
          headers: ["Step", "Incoming chunk", "Buffer before", "Action taken", "Buffer after"],
          rows: [
            ["1", "'da'", "''", "No \\r or \\n found -> break", "'da'"],
            ["2", "'ta: hel'", "'da'", "No \\r or \\n found -> break", "'data: hel'"],
            [
              "3",
              "'lo\\r'",
              "'data: hel'",
              "cr_idx == len(buf) - 1 -> hold back trailing \\r",
              "'data: hello\\r'",
            ],
            [
              "4",
              "'\\n\\r'",
              "'data: hello\\r'",
              "Pair \\r\\n -> feed_line('data: hello'); trailing \\r held back",
              "'\\r'",
            ],
            [
              "5",
              "'\\ndata: [DONE]\\n'",
              "'\\r'",
              "Pair \\r\\n -> feed_line('') dispatches 'hello'; then feed_line('data: [DONE]')",
              "''",
            ],
            [
              "6",
              "'\\n'",
              "''",
              "LF -> feed_line('') dispatches '[DONE]'",
              "''",
            ],
          ],
        },
      },
      {
        id: "field-parsing-rules",
        heading: "Field parsing rules and blank-line dispatch",
        paragraphs: [
          "Once a complete line (without its terminator) reaches feed_line(), SSEParser applies the WHATWG field grammar step by step:",
        ],
        bullets: [
          "Blank line (line == ''): calls _dispatch(). If _data_lines is empty (for example after a comment-only block like ': OPENROUTER PROCESSING\\n\\n'), _reset_event() clears metadata and returns None. Otherwise all accumulated data lines are joined with '\\n' into an SSEEvent.",
          "Comment line (line.startswith(':')): immediately returns None. OpenRouter uses comments as keep-alive heartbeats so proxies and socket read timeouts stay open during long reasoning phases.",
          "Colon splitting via line.partition(':'): if a line contains no colon, sep is '' and value is '' (matching WHATWG). When sep is ':', value.removeprefix(' ') strips at most one U+0020 space. 'data:no-space' becomes 'no-space', while 'data:  two-spaces' preserves the second space (' two-spaces').",
          "Field dispatch: data appends to _data_lines; event overwrites _event; id updates _id only if '\\0' not in value; retry parses an integer only when digits are valid; any unknown field name is silently ignored.",
          "EOF behavior: iter_sse_events() never dispatches buffered lines when the stream ends without a final blank line, ensuring truncated trailing events are discarded rather than emitted half-formed.",
        ],
      },
      {
        id: "memory-and-immutability",
        heading: "Why SSEEvent uses @dataclass(frozen=True, slots=True)",
        paragraphs: [
          "A long streaming completion can emit thousands of SSEEvent instances per turn. Enabling slots=True removes the per-instance __dict__ hash table, cutting memory overhead and accelerating attribute lookups.",
          "Setting frozen=True makes every emitted event immutable. Because events cross generator boundaries into provider decoders, telemetry hooks, or future async queues, immutability guarantees downstream consumers cannot mutate shared event records in place.",
        ],
      },
      {
        id: "spec-divergences",
        heading: "Exact WHATWG edge cases and intentional simplifications",
        paragraphs: [
          "Deep inspection of src/harness/sse.py reveals five subtle edge cases worth knowing as the harness matures:",
        ],
        table: {
          headers: ["Edge Case", "Current Behavior in sse.py", "Impact & Fix"],
          rows: [
            [
              "Unicode digits in retry:",
              "Line 72 checks value.isdigit(). In Python, '²'.isdigit() is True, so int('²') raises ValueError.",
              "Replace with value.isascii() and value.isdigit() to match WHATWG ASCII-only digit rules.",
            ],
            [
              "Leading UTF-8 BOM (U+FEFF)",
              "Not stripped at stream start. '\\ufeffdata: hi' is parsed as unknown field '\\ufeffdata' and dropped.",
              "Strip a single leading U+FEFF once before feeding the first chunk if talking to BOM-emitting servers.",
            ],
            [
              "Bare-CR (\\r\\r) at exact EOF",
              "Because trailing \\r is held back and SSEParser has no flush()/eof() method, a bare-CR stream ending right at \\r\\r never dispatches its final event.",
              "Low real-world risk (LLM APIs use LF or CRLF), solvable by adding an optional finish() hook if bare-CR servers are ever encountered.",
            ],
            [
              "Persistent lastEventId",
              "_reset_event() resets self._id = None on every dispatch (diverges from browser EventSource persistent lastEventId).",
              "Intentional simplification for stateless LLM completion streams; easy to track separately if resumable streams are added.",
            ],
            [
              "Buffer slicing complexity",
              "self._buffer = self._buffer[idx:] reallocates inside while True, which is O(N^2) if one massive chunk contains thousands of lines.",
              "Negligible for normal small SSE chunks; can switch to an integer cursor index and slice once after the loop if huge batch payloads appear.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "async-generators-aclosing",
    title: "Async generators, aclosing, and cancellation mechanics",
    subtitle:
      "Coroutines vs async generators, PEP 525/533 teardown, nested contextlib.aclosing, connection pooling, and local vs server cancellation.",
    readingTime: "9 min read",
    sourceFiles: ["src/harness/client.py", "src/harness/cli.py"],
    lead: "In synchronous Python, exiting a for loop over a file inside a with block cleans up deterministically. In asynchronous Python, breaking out of an async for loop over an async generator leaves sockets open unless you explicitly bind cleanup with contextlib.aclosing.",
    sections: [
      {
        id: "return-vs-yield",
        heading: "Coroutines (generate) vs async generators (stream)",
        paragraphs: [
          "LLMClient deliberately offers two methods over the same pooled httpx.AsyncClient. generate() is an async def coroutine with return: it awaits the entire HTTP response body, parses JSON once, and hands back a complete str. stream() is an async def function containing yield: calling client.stream(messages) does not execute its body immediately; it returns an AsyncGenerator[str, None] (typed as AsyncIterator[str]).",
          "This distinction is also a subtle typing rule for Stage 3: when defining a ModelProvider Protocol in Python, an async generator method must be declared as def stream(...) -> AsyncIterator[ModelEvent] (without async) because async def foo() -> AsyncIterator[T] actually types a coroutine that awaits to an AsyncIterator rather than returning one directly.",
        ],
      },
      {
        id: "why-aclosing-matters",
        heading: "PEP 525 and PEP 533: why early break leaks HTTP connections",
        paragraphs: [
          "Consider what happens when a consumer writes `async for chunk in client.stream(messages): break` without aclosing(). When break exits the loop, Python does NOT automatically call `await gen.aclose()`. The generator frame inside LLMClient.stream() remains suspended right at `yield content`, still inside `async with self._client.stream(...) as response:`.",
          "As a consequence, the underlying HTTP response stream stays open, the pooled socket cannot return to httpx's connection pool, and cleanup is deferred until garbage collection or asyncio.run()'s shutdown_asyncgens() hook runs much later.",
          "Wrapping the iterator in `async with contextlib.aclosing(client.stream(messages)) as stream:` guarantees deterministic teardown. The instant the block exits (via normal completion, break, return, exception, or CancelledError), __aexit__ awaits stream.aclose(), which injects GeneratorExit at the suspended yield point, unwinding every inner async with block in reverse order.",
        ],
        code: {
          title: "Nested deterministic teardown chain across cli.py and client.py",
          language: "text",
          code: `cli.py:    async with aclosing(client.stream(messages)) as stream:
              |  (early break or CancelledError)
              v  calls await stream.aclose() -> injects GeneratorExit
client.py:    async with self._client.stream("POST", "/chat/completions", ...) as response:
                 async with aclosing(iter_sse_events(response.aiter_text())) as events:
                    |  (unwinds inner generator first)
                    v  calls await events.aclose() -> closes iter_sse_events
                 exits self._client.stream() -> calls await response.aclose()
                 returns HTTP connection cleanly to httpx pool`,
        },
        callout: {
          kind: "note",
          title: "Why nested aclosing appears inside client.py too",
          body: "In LLMClient.stream(), breaking out of the inner `async for event in events:` loop upon seeing '[DONE]' is itself an early break on iter_sse_events(). Wrapping iter_sse_events() in aclosing() ensures the SSE generator closes immediately before exiting the HTTP stream block.",
        },
      },
      {
        id: "timeouts-and-pooling",
        heading: "Connection pooling and per-read timeout semantics",
        paragraphs: [
          "Stage 1 instantiated `async with httpx.AsyncClient() as client:` inside the while loop on every turn, forcing a new DNS lookup, TCP 3-way handshake, and TLS negotiation on every prompt. Stage 2 lifts httpx.AsyncClient into LLMClient.__init__ and closes it in __aexit__/aclose(), enabling persistent HTTP keep-alive across the entire session.",
          "Equally important is what `timeout=60.0` actually measures in httpx. Passing a float sets connect, read, write, and pool timeouts each to 60 seconds. During streaming, the read timeout bounds the maximum silence between consecutive socket reads, NOT the total duration of the response. Because OpenRouter sends `: OPENROUTER PROCESSING` keep-alive comments while waiting, a multi-minute reasoning stream stays alive without tripping the 60-second read timeout.",
        ],
      },
      {
        id: "cancellation-reality",
        heading: "Local cancellation vs server-side inference and SIGINT behavior",
        paragraphs: [
          "Cancelling an asyncio task or closing the HTTP stream immediately tears down the local TCP/HTTP stream and stops client-side consumption. As LLMClient.stream()'s docstring explicitly warns, closing the client socket does not guarantee immediate cancellation of token generation on upstream provider servers; providers detect client disconnect asynchronously, and partial billing may still occur.",
          "In src/harness/cli.py, pressing Ctrl+C during streaming triggers a subtle asyncio.run() behavior: asyncio.run() installs a SIGINT handler that cancels the main task (_run()). Inside _run(), the except asyncio.CancelledError block prints '[Stream cancelled]', preserves partial tokens if chunks is non-empty (otherwise pops the user prompt), and re-raises CancelledError. Because _run() itself is the cancelled task, re-raising exits the entire CLI session rather than only cancelling the active turn. Per-turn Ctrl+C cancellation in a future stage will isolate each stream inside a dedicated child asyncio.Task.",
        ],
      },
    ],
  },
  {
    id: "errors-and-real-bugs",
    title: "Error taxonomy, atomic state, and real bugs found in Stage 2",
    subtitle:
      "Mapping transport, HTTP, and HTTP-200 mid-stream failures, plus an honest audit of a real httpx.StreamClosed bug and subtle edge cases currently in the code.",
    readingTime: "10 min read",
    sourceFiles: ["src/harness/client.py", "src/harness/cli.py"],
    lead: "Building from scratch means inspecting your own code ruthlessly. Stage 2 cleanly separates transport errors from mid-stream protocol failures, and deep code review also uncovered a real bug on streaming 4xx/5xx responses that our mock tests missed.",
    sections: [
      {
        id: "error-taxonomy",
        heading: "Three failure layers and atomic turn recovery",
        paragraphs: [
          "An LLM HTTP stream can fail in three fundamentally different places: before any response arrives (network/DNS/timeout), in the HTTP status line (401 unauthorized, 429 rate limit, 500 server error), or after HTTP 200 headers have already been flushed (mid-stream JSON error or broken TCP pipe).",
        ],
        table: {
          headers: ["Failure Class", "Exception Type", "How It Happens", "CLI History Action"],
          rows: [
            [
              "Socket / Timeout",
              "httpx.TimeoutException, httpx.RequestError",
              "DNS failure, refused connection, or 60s silence between chunks.",
              "Prints error and runs messages.pop() to undo the failed user turn.",
            ],
            [
              "HTTP Status Error",
              "httpx.HTTPStatusError",
              "Provider rejects request with 401, 429, 500, or 503 before streaming begins.",
              "Intended to read body, print status + body, and run messages.pop() (see bug below).",
            ],
            [
              "Mid-stream Protocol Error",
              "harness.StreamError",
              "HTTP 200 already sent, then SSE emits {'error': ...}, malformed JSON, or TCP hits EOF before [DONE]/finish_reason.",
              "Prints StreamError message and runs messages.pop().",
            ],
            [
              "Task Cancellation",
              "asyncio.CancelledError",
              "Consumer task cancelled mid-stream (e.g., Ctrl+C).",
              "Saves partial assistant text if chunks is non-empty; otherwise pops user prompt; always re-raises.",
            ],
          ],
        },
      },
      {
        id: "streamclosed-bug",
        heading: "Real bug audit: httpx.StreamClosed on streaming 4xx/5xx",
        paragraphs: [
          "During the deep codebase audit of Stage 2b, we verified a real runtime crash path between src/harness/client.py (lines 129 to 141) and src/harness/cli.py (lines 54 to 56).",
          "Trace the exact sequence when OpenRouter returns HTTP 401 or 429 during client.stream(messages):",
        ],
        bullets: [
          "1. LLMClient.stream() opens `async with self._client.stream('POST', '/chat/completions', ...) as response:`.",
          "2. Line 141 calls `response.raise_for_status()` while still inside the async with block. Because the status is 429, raise_for_status() immediately raises httpx.HTTPStatusError.",
          "3. Unwinding the `async with self._client.stream(...)` block calls `await response.aclose()`, marking `response.is_closed = True` WITHOUT ever reading or buffering the error response body into `response._content`.",
          "4. Control jumps to cli.py line 54 (`except httpx.HTTPStatusError as e:`), which calls `await e.response.aread()` so it can print `e.response.text`.",
          "5. Inside httpx, `aread()` calls `aiter_bytes()` -> `aiter_raw()`, which sees `self.is_closed == True` and immediately raises `httpx.StreamClosed`!",
        ],
        code: {
          title: "Why it happens and the 2-line fix inside LLMClient.stream()",
          language: "python",
          code: `# Current Stage 2b code in src/harness/client.py (line 141):
async with self._client.stream("POST", "/chat/completions", json=...) as response:
    response.raise_for_status()  # Raises BEFORE body is read; __aexit__ closes stream!

# Fix: buffer error bodies while the streaming response is still open:
async with self._client.stream("POST", "/chat/completions", json=...) as response:
    if response.is_error:
        await response.aread()
    response.raise_for_status()`,
        },
        callout: {
          kind: "trap",
          title: "Why the 27 tests missed this bug",
          body: "test_generate_http_status_errors tests 401/429/500 against client.generate() (which uses self._client.post() and automatically buffers the full body before returning), not against client.stream(). Adding a parametrized test_stream_http_status_errors that reads exc.value.response.text will catch this regression permanently.",
        },
      },
      {
        id: "other-edge-cases",
        heading: "Additional Stage 2 edge cases queued for Stage 3 cleanup",
        paragraphs: [
          "Documenting current simplifications alongside working features keeps the learning log honest and gives Stage 3 a sharp checklist:",
        ],
        table: {
          headers: ["Location", "Observed Behavior", "Planned Direction"],
          rows: [
            [
              "client.py:34",
              "`if 'error' in payload:` raises StreamError even if a provider sends `{'error': null, 'choices': [...]}`.",
              "Check `if payload.get('error') is not None:`.",
            ],
            [
              "client.py:51",
              "`finish_reason is not None` treats empty string `''` as finished and collapses `'stop'`, `'length'`, `'tool_calls'`, and `'error'` into one bool.",
              "Stage 3 typed ModelEvents will preserve the exact finish_reason enum.",
            ],
            [
              "client.py:114",
              "`generate()` directly indexes `payload['choices'][0]['message']['content']`, bypassing error/empty-choices validation.",
              "Validate non-streaming responses through Pydantic models in Stage 3.",
            ],
            [
              "cli.py:29",
              "Synchronous `input()` blocks the asyncio event loop thread while waiting for the user to type.",
              "Move to `asyncio.to_thread(input, ...)` or an async terminal reader before adding background tasks or MCP.",
            ],
            [
              "cli.py:51-63",
              "On mid-stream StreamError, already-printed tokens remain on screen while `messages.pop()` removes the turn from history.",
              "Print an explicit rollback notice or adopt partial-turn state policy.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "deterministic-testing",
    title: "Deterministic async testing without live API calls",
    subtitle:
      "Constructor-injected httpx.MockTransport, custom TrackingByteStream lifecycle probes, and asyncio.Event gates for race-free cancellation tests.",
    readingTime: "7 min read",
    sourceFiles: ["tests/test_client.py", "tests/test_sse.py", "pyproject.toml"],
    lead: "Testing streaming network code with real APIs is slow, expensive, and non-deterministic. Testing it with monkeypatches is brittle. Stage 2 achieves 27 fast, race-free tests by making the HTTP transport a first-class constructor argument.",
    sections: [
      {
        id: "di-mock-transport",
        heading: "Why constructor transport injection beats monkeypatching",
        paragraphs: [
          "LLMClient.__init__ accepts `transport: httpx.AsyncBaseTransport | None = None` and forwards it straight into `httpx.AsyncClient(..., transport=self.transport)`. In production, transport is None and httpx uses its real async socket pool. In tests, passing `httpx.MockTransport(handler)` intercepts requests at the exact lowest boundary inside httpx.",
          "Because nothing above the transport layer is mocked, every test exercises the real LLMClient headers, base URL joining, JSON serialization, response.aiter_text() UTF-8 decoder, SSEParser, parse_stream_payload(), and contextlib.aclosing() teardown.",
        ],
      },
      {
        id: "tracking-byte-stream",
        heading: "TrackingByteStream and asyncio.Event cancellation gates",
        paragraphs: [
          "Asserting that `client.stream()` yields the right strings is easy. Proving that an early `break` or a mid-stream `task.cancel()` actually closes the underlying HTTP stream requires two testing primitives built directly into tests/test_client.py:",
        ],
        bullets: [
          "Lifecycle probe (`self.closed = True` in `aclose()`): TrackingByteStream subclasses httpx.AsyncByteStream and flips a boolean flag when httpx closes the response stream. Every streaming test finishes with `assert raw_stream.closed is True`.",
          "Synchronization gate (`gate: asyncio.Event | None`): After yielding chunk 0, TrackingByteStream awaits `self._gate.wait()`. In test_stream_cancellation_closes_response_and_preserves_partial, the consumer task signals `first_chunk_received.set()` on receiving 'Hello', the test awaits that event, calls `task.cancel()`, and asserts three invariants: CancelledError propagated, partial output ['Hello'] was captured, and raw_stream.closed is True. Zero asyncio.sleep() calls, zero flakiness.",
        ],
        code: {
          title: "Deterministic mid-stream cancellation test (tests/test_client.py)",
          language: "python",
          code: `gate = asyncio.Event()
first_chunk_received = asyncio.Event()
raw_stream = TrackingByteStream(
    [
        b'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\\n\\n',
        b'data: {"choices": [{"delta": {"content": " never reached"}, "finish_reason": "stop"}]}\\n\\n',
    ],
    gate=gate,
)

transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
received: list[str] = []

async def consume(client: LLMClient) -> None:
    async with aclosing(client.stream([{"role": "user", "content": "Hi"}])) as stream:
        async for chunk in stream:
            received.append(chunk)
            first_chunk_received.set()

async with LLMClient("test-key", "test-model", transport=transport) as client:
    task = asyncio.create_task(consume(client))
    await first_chunk_received.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

assert received == ["Hello"]
assert raw_stream.closed is True`,
        },
      },
      {
        id: "coverage-inventory",
        heading: "Complete inventory of the 27 tests in Stage 2b",
        paragraphs: [
          "Configured with pytest-asyncio (`asyncio_mode = 'auto'` and `asyncio_default_fixture_loop_scope = 'function'` in pyproject.toml), the full test suite runs in fractions of a second:",
        ],
        table: {
          headers: ["Suite", "Count", "Scenarios Verified"],
          rows: [
            [
              "tests/test_sse.py",
              "10 tests",
              "Single event, optional space after ':', multiline data joining, ': comment' keepalives, event/id/retry + unknown fields, NUL in id & non-digit retry, CRLF endings, arbitrary chunk splits across '\\r' | '\\n', incomplete trailing EOF discard, async iter_sse_events.",
            ],
            [
              "tests/test_client.py (pure)",
              "6 tests",
              "Valid delta, empty delta returning None, finish_reason setting finished=True, usage-only chunk with empty choices, malformed JSON raising StreamError, HTTP-200 mid-stream error object raising StreamError.",
            ],
            [
              "tests/test_client.py (MockTransport)",
              "11 tests",
              "generate() success + header/URL assertions, parametrized 401/429/500 HTTPStatusError (3 cases), ConnectError, ReadTimeout, streaming deltas + keepalive/usage filtering, interrupted EOF StreamError + partial capture, mid-stream error StreamError, early break with aclosing closing stream, task cancellation with Event gate.",
            ],
          ],
        },
      },
    ],
  },
];
