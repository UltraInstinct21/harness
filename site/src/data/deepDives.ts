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
          kind: "note",
          title: "Fixed in Stage 3 provider adapters",
          body: "Stage 3 eliminated this bug inside both OpenAICompatibleProvider.stream() and AnthropicProvider.stream() by checking if response.status_code >= 400 and calling await response.aread() while still inside async with self._client.stream(...), then raising a normalized ProviderError. cli.py no longer imports httpx at all. Legacy client.py retains its Stage 2 behavior for backward compatibility.",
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
        heading: "Scaling from 27 Stage 2 tests to 391 tests across 27 suites",
        paragraphs: [
          "Use uv run pytest --collect-only -q to inspect the suite inventory. To run a single behavior in isolation, try uv run pytest tests/test_workflow_tools.py -q.",
        ],
        table: {
          headers: ["Suite", "Count", "Coverage"],
          rows: [
            [
              "tests/test_openai_provider.py",
              "117 tests",
              "Message translation, body construction, retry-after parsing, HTTP error mapping, _StreamNormalizer state machine, MockTransport E2E streams, tool calls, lifecycle, and OpenRouter attribution.",
            ],
            [
              "tests/test_client.py",
              "17 tests",
              "Legacy Stage 2 LLMClient backward compatibility: generate(), HTTP 401/429/500, ConnectError, ReadTimeout, streaming keepalives, EOF truncation, mid-stream errors, early break with aclosing, and Event-gated cancellation.",
            ],
            [
              "tests/test_anthropic_provider.py",
              "12 tests",
              "Anthropic /v1/messages headers, top-level system extraction, consecutive same-role merging, typed SSE normalizer, split input/output usage merging, and HTTP 401/429/529 error mapping.",
            ],
            [
              "tests/test_provider_exceptions.py",
              "12 tests",
              "ProviderError inheritance hierarchy, default status codes, retryable flags, retry_after metadata, and exceptions.py re-exports.",
            ],
            [
              "tests/test_provider_registry.py",
              "18 tests",
              "ProviderConfig name normalization, SecretStr masking, register/overwrite rules, unknown provider errors, and built-in openai/openrouter/anthropic factories.",
            ],
            [
              "tests/test_cli.py",
              "22 tests",
              "TUI rendering, headless output, import isolation, restart, workspace selection, branch navigation, history filtering and storage failures.",
            ],
            [
              "tests/test_context.py",
              "9 tests",
              "Input estimates, repeated compaction, tool pairing, local overflow, summary rejection and branch recovery.",
            ],
            [
              "tests/test_sessions.py",
              "11 tests",
              "Record validation, interrupted writes, concurrent appends, export isolation, redaction, tool replay and a 1,100-message chain.",
            ],
            [
              "tests/test_sse.py",
              "10 tests",
              "WHATWG SSE framing: optional space after ':', multiline data joining, comments, event/id/retry, NUL rejection, CRLF chunk splits across '\\r' | '\\n', and async iter_sse_events.",
            ],
            [
              "tests/test_tools.py",
              "12 tests",
              "Tool schema generation and invariants, ToolRegistry lookup/overwrite/error normalization/timeouts/cancellation, StreamAccumulator parallel/malformed/unclosed calls, Anthropic tools serialization, and a 2-turn mocked OpenAI tool round trip.",
            ],
            [
              "tests/test_model_provider.py",
              "9 tests",
              "Structural @runtime_checkable ModelProvider compliance without inheritance, plain def stream() verification via inspect, context manager lifecycle, and MetadataProvider.",
            ],
            [
              "tests/test_types.py",
              "9 tests",
              "ContentBlock and StreamEvent discriminated unions, Usage AliasChoices cross-provider parsing, Message factories, field validation, and FrozenModel immutability.",
            ],
            [
              "tests/test_agent_loop.py",
              "10 tests",
              "Scripted ModelProvider tests covering direct text, parallel multi-step tool calls, malformed/unknown tool self-correction, tool output truncation, max_turns/max_tool_calls/max_total_tokens budgets, retries vs fatal errors, and mid-tool cancellation rollback.",
            ],
            [
              "tests/test_runtime.py",
              "12 tests",
              "LocalRuntime protocol check, explicit workspace opt-out, atomic writes + POSIX mode preservation, missing/dir/binary/UTF-8/size errors, '..' and symlink traversal blocking, shell exit codes/cwd/output cap, process-group timeout killpg, and cancellation cleanup.",
            ],
            [
              "tests/test_builtin_tools.py",
              "8 tests",
              "File discovery, content search, moves and deletion, line ranges, atomic edits, output truncation and shell execution.",
            ],
            [
              "tests/test_permissions.py",
              "7 tests",
              "read_only, workspace, ask (with async handler and session approval), headless non-blocking denial, unrestricted + tool_overrides, and ToolRegistry enforcement without invoking denied tools.",
            ],
            ["tests/test_stage13.py", "7 tests", "ACP translation, remote approval, cancellation, replay and stdio interoperability."],
            ["tests/test_stage12.py", "6 tests", "MCP discovery, permissions, process isolation, result conversion and CLI integration."],
            ["tests/test_stage11.py", "10 tests", "Hook order and failures, permission checks, custom tools, skill discovery and trusted extension cleanup."],
            ["tests/test_stage10.py", "17 tests", "Configuration precedence, project restrictions, retry boundaries, logging, cost estimates and CLI wiring."],
            ["tests/test_tui_review.py", "21 tests", "Live checklists, tool review, diffs and response timing."],
            ["tests/test_tui_improvements.py", "12 tests", "Terminal rendering, interaction and keybindings."],
            ["tests/test_tui_perf.py", "4 tests", "Rendering work during streaming and scrolling."],
            ["tests/test_tui_ux.py", "7 tests", "Pickers, session navigation and terminal actions."],
            ["tests/test_web_fetch.py", "3 tests", "HTTP responses, output formats and host restrictions."],
            ["tests/test_workflow_tools.py", "3 tests", "Task lists and interactive questions."],
            [
              "tests/test_provider_contract.py",
              "6 tests",
              "Shared parametrized contract tests (3 tests x 2 providers) proving OpenAI and Anthropic wire fixtures produce identical text streams, tool-call streams, and 401/429 exceptions.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "multi-provider-normalization",
    title: "Normalizing incompatible LLM wire protocols behind one Protocol",
    subtitle:
      "Plain-def async generator Protocols, Pydantic v2 discriminated unions, OpenAI vs Anthropic SSE state machines, and Stage 3 edge cases.",
    readingTime: "11 min read",
    sourceFiles: [
      "src/harness/types.py",
      "src/harness/provider/base.py",
      "src/harness/provider/openai.py",
      "src/harness/provider/anthropic.py",
      "src/harness/provider/registry.py",
    ],
    lead: "OpenAI-compatible APIs and the Anthropic Messages API disagree on almost every wire detail: auth headers, system prompt placement, role alternation rules, tool argument encoding, SSE event framing, and where token usage arrives. Stage 3 absorbs all of those differences into two pure normalizers so the CLI and future agent loop stay completely vendor-blind.",
    sections: [
      {
        id: "protocol-plain-def",
        heading: "Why ModelProvider.stream() is declared with def, not async def",
        paragraphs: [
          "One of the sharpest typing traps in modern Python appears when declaring a streaming method inside a typing.Protocol. In concrete adapters (OpenAICompatibleProvider and AnthropicProvider), stream() is implemented as an async generator function (`async def stream(self, request) -> AsyncIterator[StreamEvent]: ... yield ev`).",
          "When you call an async generator function, Python does NOT return a coroutine that you await; it immediately returns an AsyncGenerator object that you iterate with `async for`. Inside a Protocol stub (which has `...` instead of `yield`), writing `async def stream(...) -> AsyncIterator[StreamEvent]` tells type checkers the return type is `Coroutine[Any, Any, AsyncIterator[StreamEvent]]`, which is wrong. Declaring plain `def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]: ...` matches runtime behavior and static typing, and tests/test_model_provider.py explicitly verifies this with `inspect.iscoroutinefunction`.",
        ],
        code: {
          title: "Structural Protocol without inheritance (src/harness/provider/base.py)",
          language: "python",
          code: `@runtime_checkable
class ModelProvider(Protocol):
    @property
    def name(self) -> str: ...

    def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]: ...

    async def aclose(self) -> None: ...
    async def __aenter__(self) -> Self: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...`,
        },
      },
      {
        id: "openai-vs-anthropic",
        heading: "OpenAI / OpenRouter vs Anthropic wire format comparison",
        paragraphs: [
          "Every adapter translates in two directions: ModelRequest -> vendor HTTP JSON on the way out, and raw SSEEvent -> canonical StreamEvent on the way back. Comparing both wire formats side by side shows why naive wrapper layers leak vendor assumptions:",
        ],
        table: {
          headers: ["Dimension", "OpenAI / OpenRouter (openai.py)", "Anthropic Messages API (anthropic.py)", "Canonical harness Model"],
          rows: [
            [
              "Endpoint & Auth",
              "POST /chat/completions with Authorization: Bearer <key>",
              "POST /v1/messages with x-api-key + anthropic-version: 2023-06-01",
              "ProviderConfig(provider, api_key=SecretStr(...))",
            ],
            [
              "System prompt",
              "Prepended as {'role': 'system', 'content': ...} inside messages[]",
              "Extracted from request.system and role='system' messages into top-level 'system' string joined by '\\n\\n'",
              "ModelRequest.system or Message.system(...)",
            ],
            [
              "max_tokens",
              "Optional; omitted when None",
              "Mandatory on Anthropic; defaults to DEFAULT_MAX_TOKENS = 4096 when None",
              "ModelRequest.max_tokens: int | None",
            ],
            [
              "Tool calls (outgoing)",
              "assistant.tool_calls[] with arguments JSON-stringified via json.dumps()",
              "assistant.content[] block with type='tool_use' and native dict in 'input'",
              "ToolCallBlock(id, name, arguments: dict)",
            ],
            [
              "Tool results (outgoing)",
              "Expanded into N separate role='tool' messages; is_error prefixed as 'Error: '",
              "Mapped to role='user' tool_result blocks (native is_error); consecutive same-role messages merged via _append_or_merge()",
              "Message.tool_result(tool_call_id, content, is_error)",
            ],
            [
              "SSE framing & end",
              "Data-only events, finish_reason chunk followed by usage chunk (choices: []), then data: [DONE]",
              "Typed SSE event: fields (message_start, ping, content_block_start/delta/stop, message_delta, message_stop, error)",
              "Shared src/harness/sse.py -> 8-variant StreamEvent union",
            ],
            [
              "Token usage",
              "Single trailing chunk (requires stream_options: {'include_usage': True}) with prompt_tokens/completion_tokens",
              "Split across message_start (input_tokens) and message_delta (output_tokens); combined into Usage with total_tokens",
              "Usage with AliasChoices('prompt_tokens', 'input_tokens')",
            ],
            [
              "Stop reasons",
              "'tool_calls' and 'function_call' normalized to 'tool_use'",
              "'end_turn'/'stop_sequence' -> 'stop', 'max_tokens' -> 'length', 'refusal' -> 'content_filter'",
              "MessageEndEvent(finish_reason='stop' | 'length' | 'tool_use' | 'content_filter')",
            ],
          ],
        },
      },
      {
        id: "pure-normalizers",
        heading: "Pure I/O-free normalizers and subtle stream sequencing",
        paragraphs: [
          "Both adapters separate HTTP streaming from JSON state transitions via dedicated normalizer classes (_StreamNormalizer and _AnthropicStreamNormalizer). Each normalizer exposes feed(...) -> list[StreamEvent] and finish() -> list[StreamEvent], requiring zero network mocking to unit test.",
          "One non-obvious sequencing rule appears in OpenAI's _StreamNormalizer: when a chunk arrives with finish_reason='stop', OpenAI has NOT yet sent the trailing usage-only chunk (which arrives next with choices=[] before [DONE]). Therefore _StreamNormalizer records self.finish_reason and closes open tool calls on the finish_reason chunk, but deliberately waits until finish() (triggered by [DONE] or EOF) to emit MessageEndEvent(finish_reason=..., usage=self.usage) with complete token counts attached.",
          "Anthropic has the opposite split: input_tokens arrives in message_start, while output_tokens arrives at the very end in message_delta. _AnthropicStreamNormalizer caches self.input_tokens across the stream and emits cumulative UsageEvent snapshots so MessageEndEvent on message_stop carries the combined input, output, and total token counts.",
        ],
        callout: {
          kind: "invariant",
          title: "UsageEvent semantics are cumulative snapshots",
          body: "AnthropicProvider emits two UsageEvents per turn (initial input count on message_start, updated input+output count on message_delta), while OpenAICompatibleProvider emits one at the end. Consumers must replace their stored usage on each UsageEvent rather than summing them.",
        },
      },
      {
        id: "stage-3-audit",
        heading: "Honest audit: real bugs and subtle edge cases found in Stage 3",
        paragraphs: [
          "Auditing all 19 Stage 3 files turned up three real bugs and several subtle asymmetries worth tracking as the project enters Stage 4:",
        ],
        table: {
          headers: ["Location", "Observed Issue", "Fix / Mitigation"],
          rows: [
            [
              "provider/openai.py:323",
              "openrouter_provider() passes extra_headers=headers alongside **kwargs into OpenAICompatibleProvider(), raising TypeError if a caller passes extra_headers, base_url, or provider_name.",
              "Pop and merge extra_headers from kwargs before forwarding (registry.py currently works around this with a branch).",
            ],
            [
              "provider/openai.py:176 & anthropic.py:220",
              "Malformed usage fields (for example negative or non-integer token counts) raise raw pydantic.ValidationError directly out of stream() instead of ProviderError.",
              "Catch ValidationError inside the normalizers or stream() and wrap into ProviderError.",
            ],
            [
              "sse.py:77 & 114",
              "Adding SSEParser.flush() at EOF emits an unterminated trailing line on TCP drop. A mid-JSON disconnect like 'data: {\"choices\": [' becomes a non-retryable 'Malformed stream JSON' error instead of a retryable unexpected EOF.",
              "Either follow WHATWG EOF discard (no flush on partial JSON) or mark EOF-flushed decode failures as retryable.",
            ],
            [
              "openai.py:49 & anthropic.py:119",
              "Message.assistant('') produces content: null without tool_calls on OpenAI, and content: [] on Anthropic; both providers reject empty assistant turns.",
              "Validate non-empty assistant content or guard empty blocks before appending.",
            ],
            [
              "cli.py:31-41",
              "Checks os.environ[api_key_env] before registry.create(); setting PROVIDER=typo without OPENROUTER_API_KEY reports a missing OPENROUTER_API_KEY instead of an unknown provider.",
              "Validate provider_name in registry before reading environment variables.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "native-tool-calling",
    title: "Native tool calling, safe execution, and stream accumulation",
    subtitle:
      "Single-source-of-truth Pydantic schemas, sync thread-pool timeout offloading, StreamAccumulator state machines, and a Stage 4 protocol bug audit.",
    readingTime: "10 min read",
    sourceFiles: [
      "src/harness/tools/base.py",
      "src/harness/tools/registry.py",
      "src/harness/tools/accumulator.py",
      "tests/test_tools.py",
    ],
    lead: "Turning an LLM from a text generator into an agent requires three clean boundaries: declaring tools without duplicating schemas, reassembling fragmented streaming JSON arguments without crashing, and executing untrusted model calls so recoverable failures become model-readable feedback instead of process crashes.",
    sections: [
      {
        id: "schema-single-source",
        heading: "One Pydantic model for both wire JSON Schema and runtime validation",
        paragraphs: [
          "Hand-writing JSON Schema dicts separately from Python handler signatures is a classic source of silent bugs: a parameter gets renamed in Python, the JSON Schema still advertises the old name, and the LLM loops on invalid calls. Stage 4 avoids that drift completely by making `Tool` (`@dataclass(frozen=True, slots=True)` in `src/harness/tools/base.py`) wrap a `BaseModel` subclass directly as `args_model`.",
          "Calling `tool.spec` derives a provider-independent `ToolSpec` directly from `args_model.model_json_schema()`. At invocation time, `args_model.model_validate(raw_args)` validates and coerces the untrusted dict before the handler ever runs. Because `ToolRegistry.to_specs()` sorts tools lexicographically by name, outgoing tool lists remain deterministic across runs (which also improves provider prompt-prefix caching).",
        ],
        table: {
          headers: ["Layer", "OpenAI / OpenRouter (openai.py)", "Anthropic Messages API (anthropic.py)"],
          rows: [
            [
              "Request tool declaration",
              "tools: [{'type': 'function', 'function': {'name', 'description', 'parameters': spec.input_schema}}]",
              "tools: [{'name', 'description', 'input_schema': spec.input_schema}]",
            ],
            [
              "Empty request.tools",
              "Omitted from JSON body completely",
              "Omitted from JSON body completely",
            ],
            [
              "Streamed tool call arrival",
              "delta.tool_calls[] indexed fragments -> ToolCallStart / Delta / End on finish_reason",
              "content_block_start (tool_use) -> content_block_delta (input_json_delta) -> content_block_stop",
            ],
            [
              "Tool result feedback turn",
              "Separate role='tool' message; is_error prefixed as 'Error: ' in content",
              "Merged into role='user' content[] as type='tool_result' with native is_error bool",
            ],
          ],
        },
      },
      {
        id: "safe-execution-timeouts",
        heading: "Error normalization, sync thread offloading, and cancellation propagation",
        paragraphs: [
          "Tool execution sits on the boundary between untrusted LLM output and real side effects. In `src/harness/tools/registry.py`, `ToolRegistry.execute(call, default_timeout=...)` treats failures along a strict two-way split:",
        ],
        bullets: [
          "Recoverable tool errors become `ToolResultBlock(is_error=True)`: unknown tool names (listing sorted available tools), Pydantic `ValidationError` (formatted via `_format_validation_error` into concise `field.path: msg` strings without noisy tracebacks), `TimeoutError`, and unexpected handler `Exception` crashes. Returning these as tool results lets the LLM self-correct on its next turn.",
          "Control-flow cancellation propagates untouched: since Python 3.8+, `asyncio.CancelledError` inherits from `BaseException` rather than `Exception`. Catching `except Exception:` ensures cancelling an outer agent task immediately aborts an in-flight tool instead of turning cancellation into a bogus tool error.",
          "Sync handlers run in `asyncio.to_thread(...)`: `asyncio.wait_for` can only interrupt coroutine `await` points. Calling a blocking `def` handler directly on the event loop thread would freeze the entire loop and ignore timeouts. Offloading non-coroutine handlers to a worker thread lets `wait_for` return a timeout `ToolResultBlock` immediately (note the Python runtime caveat: the underlying OS thread cannot be forcibly killed and finishes in the background).",
        ],
        code: {
          title: "Timeout precedence and sync/async dispatch (src/harness/tools/registry.py)",
          language: "python",
          code: `async def _invoke_with_timeout(
    tool: Tool,
    raw_args: dict[str, object],
    timeout: float | None,
) -> str:
    validated = tool.args_model.model_validate(raw_args)

    async def _run() -> str:
        if inspect.iscoroutinefunction(tool.handler):
            result = await tool.handler(validated)
        else:
            result = await asyncio.to_thread(tool.handler, validated)
            if inspect.isawaitable(result):
                result = await result
        return _normalize_output(result)

    if timeout is None:
        return await _run()
    return await asyncio.wait_for(_run(), timeout=timeout)`,
        },
      },
      {
        id: "stream-accumulator",
        heading: "Inside StreamAccumulator: parallel calls, empty args, and split usage",
        paragraphs: [
          "Providers emit fine-grained streaming events (`TextDeltaEvent`, `ToolCallStartEvent`, `ToolCallDeltaEvent`, `ToolCallEndEvent`, `UsageEvent`), but an agent loop needs a single complete assistant `Message` plus its list of executable `ToolCallBlock`s at the end of a turn. `StreamAccumulator` (`src/harness/tools/accumulator.py`) bridges that gap as a pure, I/O-free state machine.",
          "Multiple parallel tool calls can interleave deltas over the same stream, so `_pending: dict[str, _PendingToolCall]` buffers raw argument chunks keyed by `call_id`. On `ToolCallEndEvent`, `_finalize_tool_call()` joins the buffered chunks, treats empty/whitespace strings as `{}` (for zero-argument tools), parses JSON, verifies the root value is a `dict`, and either appends a `ToolCallBlock` or records a `MalformedToolCall`. `accumulate_stream()` also duck-types `hasattr(events, 'aclose')` so async generators close deterministically while plain `AsyncIterator` test doubles still work.",
        ],
        callout: {
          kind: "trap",
          title: "High-impact protocol trap found in Stage 4 audit",
          body: "When a streamed tool call has invalid JSON or ends without ToolCallEndEvent, StreamAccumulator records it in malformed_tool_calls and omits it from AccumulatedResponse.message.content. Calling MalformedToolCall.to_tool_result() and sending it on the next turn causes BOTH OpenAI and Anthropic to reject the request with HTTP 400 because the preceding assistant message has no matching tool_call / tool_use ID. Stage 5's agent loop must either omit orphan tool results (and inject a user correction message) or preserve a synthetic tool call block.",
        },
      },
      {
        id: "stage-4-audit",
        heading: "Honest audit: real bugs and subtle edge cases found in Stage 4",
        paragraphs: [
          "Inspecting `src/harness/tools/` and `tests/test_tools.py` line by line surfaced five concrete bugs and several subtle edge cases to tighten up before or during Stage 5:",
        ],
        table: {
          headers: ["Location", "Observed Issue", "Fix / Mitigation"],
          rows: [
            [
              "tools/accumulator.py:34, 121-196",
              "MalformedToolCall.to_tool_result() references a tool_call_id that was omitted from AccumulatedResponse.message.content, triggering HTTP 400 on both OpenAI and Anthropic if appended to messages.",
              "Either include a placeholder/raw tool call block when emitting an error tool result, or send malformed-call feedback as a plain user/system correction instead of an orphan ToolResultBlock.",
            ],
            [
              "tools/base.py:13, 41",
              "_TOOL_NAME_RE.match(self.name) uses '$' which in Python regex matches before a trailing newline ('add\\n' passes validation).",
              "Use _TOOL_NAME_RE.fullmatch(self.name) or anchor with \\Z.",
            ],
            [
              "tools/registry.py:101-119",
              "Handler-raised TimeoutError is caught by the outer except TimeoutError; if effective_timeout is None it formats 'timed out after Nones.', and if set it hides the handler's real message.",
              "Wrap only asyncio.wait_for (or isolate timeout vs handler exceptions) so internal handler timeouts report their actual cause.",
            ],
            [
              "tools/registry.py:26, 108-113",
              "Pydantic ValidationError raised internally inside a tool handler is caught alongside args_model validation and falsely reported to the LLM as 'Invalid arguments for tool ...'.",
              "Run tool.args_model.model_validate(raw_args) in its own try/except ValidationError block before calling the handler.",
            ],
            [
              "tools/base.py:47 & registry.py:82",
              "timeout <= 0 evaluates to False for float('nan'), letting NaN pass into asyncio.wait_for; _normalize_output() also crashes with TypeError if a handler returns a dict/list containing BaseModel or datetime objects.",
              "Check math.isfinite(timeout) and timeout > 0, and pass default=str or Pydantic TypeAdapter to json.dumps().",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "core-agent-loop",
    title: "Inside the core agent loop: budgets, safe retries, and rollback invariants",
    subtitle:
      "Event-driven async orchestration without graph frameworks, pre-turn vs per-tool budgets, safe retry boundaries, and dangling tool-call rollback.",
    readingTime: "10 min read",
    sourceFiles: [
      "src/harness/agent/loop.py",
      "src/harness/agent/state.py",
      "src/harness/agent/events.py",
      "src/harness/cli.py",
      "tests/test_agent_loop.py",
    ],
    lead: "An agent loop looks deceptively short on a whiteboard: call the model, run tools, repeat until done. The real engineering lives in what happens when a run hits a budget cap mid-turn, gets rate-limited after streaming half a sentence, or gets cancelled while a tool is suspended.",
    sections: [
      {
        id: "event-driven-orchestration",
        heading: "Why Agent.run() yields 10 typed AgentEvents instead of returning a string",
        paragraphs: [
          "Returning only a final string from an autonomous loop hides everything happening across multi-step tool execution: users stare at a frozen screen while tools run, and downstream systems cannot log token usage or display live progress. Instead, `Agent.run(prompt, *, state=None) -> AsyncIterator[AgentEvent]` streams a Pydantic v2 discriminated union (`events.py`) covering every lifecycle boundary: `RunStartedEvent`, `TurnStartedEvent`, `AgentTextDeltaEvent`, `MessageCompletedEvent`, `ToolExecutionStartedEvent`, `ToolExecutionCompletedEvent`, `UsageUpdatedEvent`, `RunCompletedEvent`, `RunCancelledEvent`, and `RunFailedEvent`.",
          "Inside each turn (`loop.py:182-192`), `Agent` feeds every incoming `StreamEvent` into a fresh `StreamAccumulator` while immediately forwarding non-empty `TextDeltaEvent`s as `AgentTextDeltaEvent`s. That single loop gives callers live token rendering AND a cleanly assembled `AccumulatedResponse` once the stream ends.",
        ],
        table: {
          headers: ["Budget Guard", "Where Checked", "Default", "StopReason / Effect"],
          rows: [
            [
              "max_turns",
              "Pre-turn (_check_pre_turn_budget)",
              "10",
              "StopReason='max_turns', state.status='budget_exceeded'",
            ],
            [
              "max_tool_calls",
              "Before each tool (_check_tool_budget)",
              "25",
              "Rolls back incomplete_turn_start, StopReason='max_tool_calls'",
            ],
            [
              "max_duration_seconds",
              "Pre-turn and before each tool",
              "None",
              "StopReason='max_duration' (checks elapsed time.monotonic())",
            ],
            [
              "max_total_tokens",
              "Pre-turn (_check_pre_turn_budget)",
              "None",
              "StopReason='max_tokens' when state.total_usage.total_tokens reaches limit",
            ],
            [
              "max_tool_output_chars",
              "After each tool / malformed call",
              "16,000",
              "Slices content[:max_chars] + '\\n...[truncated]' to protect context window",
            ],
          ],
        },
      },
      {
        id: "safe-retry-boundary",
        heading: "Safe provider retries: only before the first emitted token",
        paragraphs: [
          "Retrying an LLM call blindly is dangerous. If a provider fails with HTTP 429 or 503 before yielding any text, re-sending the exact same `ModelRequest` is idempotent. If the stream fails after 20 tokens have already been forwarded as `AgentTextDeltaEvent`s to the user, silently retrying would print a duplicate or contradictory second reply on screen. And retrying an entire turn after tools have already run would replay side effects.",
          "`Agent.run()` enforces this exact invariant with a single `yielded_text` boolean (`loop.py:180-206`): retries execute only when `exc.retryable and not yielded_text and attempt < max_provider_retries`. Backoff honors `exc.retry_after` (clamped to `>= 0.0`) when present, falling back to `retry_base_delay * (2 ** attempt)`.",
        ],
        code: {
          title: "Idempotent retry guard in src/harness/agent/loop.py (lines 194 to 215)",
          language: "python",
          code: `except ProviderError as exc:
    can_retry = (
        exc.retryable
        and not yielded_text
        and attempt < self._config.max_provider_retries
    )
    if can_retry:
        delay = _retry_delay(exc, attempt, self._config.retry_base_delay)
        if delay > 0:
            await asyncio.sleep(delay)
        continue

    state.status = "failed"
    yield RunFailedEvent(
        run_id=run_id,
        error=exc.message,
        retryable=exc.retryable,
    )
    return`,
        },
      },
      {
        id: "dangling-tool-call-rollback",
        heading: "The incomplete_turn_start rollback invariant",
        paragraphs: [
          "Both OpenAI and Anthropic enforce a strict conversation-history invariant: every assistant `ToolCallBlock` (`tool_calls` / `tool_use`) MUST be followed by a matching `ToolResultBlock` (`role='tool'` / `tool_result`) before the next user message. If an agent turn requests two tools, runs tool 1, and then hits `max_tool_calls` or gets cancelled by `Ctrl+C` during tool 2, leaving that half-answered assistant message inside `state.messages` permanently poisons the session with HTTP 400 errors on every subsequent prompt.",
          "`loop.py` prevents dangling tool calls by recording `incomplete_turn_start = len(state.messages)` right before appending an assistant message that contains tool calls (`line 243`), clearing it only after every tool call in the turn has appended its `Message.tool_result(result)` (`line 330`). On mid-turn budget stop or `asyncio.CancelledError`, `del state.messages[incomplete_turn_start:]` slices off the entire incomplete turn atomically.",
        ],
        callout: {
          kind: "invariant",
          title: "Avoiding orphan tool results for malformed calls",
          body: "In Stage 4's audit we saw that StreamAccumulator omits malformed JSON tool calls from response.message.content. Stage 5 handles this directly in loop.py:272-283 by appending malformed.to_tool_result().content as a plain Message.user(...) instead of an orphan role='tool' message with an unmatched tool_call_id.",
        },
      },
      {
        id: "stage-5-audit",
        heading: "Honest audit: real bugs and subtle edge cases found in Stage 5",
        paragraphs: [
          "Auditing `src/harness/agent/` and `src/harness/cli.py` alongside the provider adapters uncovered several subtle bugs that unit tests with `_ScriptedProvider` did not exercise because scripted tests skip wire-level provider validation:",
        ],
        table: {
          headers: ["Location", "Observed Issue", "Fix / Mitigation"],
          rows: [
            [
              "agent/loop.py:272-327",
              "When one turn has BOTH a malformed tool call and a valid tool call, Step 9 appends Message.user(...) BEFORE Step 10 appends Message.tool_result(...), producing assistant -> user -> tool which OpenAI rejects with HTTP 400.",
              "Execute valid tool calls (Step 10) first so role='tool' messages immediately follow the assistant message, then append malformed-call user feedback.",
            ],
            [
              "agent/loop.py:245 & accumulator.py:199",
              "A turn containing ONLY a malformed tool call (no text, no valid calls) appends Message.assistant(content=[]) to state.messages, which Anthropic rejects (content: []) and OpenAI rejects (content: null without tool_calls).",
              "Skip appending an empty assistant message when only malformed calls occurred, or insert a minimal placeholder note.",
            ],
            [
              "agent/loop.py:134, 209-227",
              "Message.user(prompt) is appended before Turn 1; if Turn 1 fails with a fatal ProviderError, mid-stream error, pre-turn budget stop, or cancellation, the user prompt remains orphaned in state.messages.",
              "Track initial_msg_count before appending Message.user(prompt) and roll back on Turn-1 failure if no assistant turn completed.",
            ],
            [
              "agent/loop.py:124-150",
              "max_turns, max_tool_calls, and max_duration_seconds reset per run(), while max_total_tokens checks session-cumulative state.total_usage (permanently tripping future REPL prompts on a reused AgentState).",
              "Track per-run token usage separately from session totals, or name the budget explicitly as session vs run scope.",
            ],
            [
              "agent/loop.py:332-342 & cli.py:104-108",
              "Yielding RunCancelledEvent inside except CancelledError suspends before re-raise (a consumer breaking on RunCancelledEvent swallows CancelledError), and cli.py prints both '[Run cancelled]' and '[Cancelled]'.",
              "Either handle CancelledError cleanly at one boundary or document that consumers must not break on RunCancelledEvent.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "local-runtime-permissions",
    title: "Local runtime mechanics, coding tools, and permission boundaries",
    subtitle:
      "Workspace path confinement, same-directory atomic writes, process-group SIGTERM/SIGKILL cleanup, head/tail truncation, and what permission policies can and cannot protect.",
    readingTime: "11 min read",
    sourceFiles: [
      "src/harness/runtime/local.py",
      "src/harness/tools/builtin.py",
      "src/harness/permissions.py",
      "tests/test_runtime.py",
    ],
    lead: "Giving an LLM filesystem and shell tools moves the harness from pure network code into OS systems programming. Stage 6 separates execution mechanics behind a swappable Runtime protocol, pairs four focused coding tools with head/tail truncation, and states the security boundary plainly: workspace path checks guard file tools, not arbitrary shell commands.",
    sections: [
      {
        id: "runtime-mechanics",
        heading: "Inside LocalRuntime: confinement, atomic writes, and process groups",
        paragraphs: [
          "Every file and shell operation in `src/harness/runtime/local.py` enforces concrete OS-level invariants so future container or remote runtimes can implement the same `@runtime_checkable Runtime` protocol (`runtime/base.py`):",
        ],
        bullets: [
          "Workspace path confinement (`resolve_path`): computes `(workspace_root / path).resolve()` and verifies `target.is_relative_to(workspace_root)`. Resolving first blocks `..` traversals, out-of-root absolute paths, prefix collisions (such as `/work` vs `/work2`), and symlinks pointing outside the workspace.",
          "Safe text reading (`_read_file_sync`): runs inside `asyncio.to_thread`, rejects directories and files over `max_file_bytes` (default 2 MiB), checks the first 8 KiB for NUL bytes (`b'\\x00'`) to reject binaries, and decodes strict UTF-8.",
          "Same-directory atomic writes (`_write_file_sync`): creates `tempfile.NamedTemporaryFile(dir=target.parent, delete=False)` so the temp file sits on the same filesystem, calls `flush()` + `os.fsync()`, copies existing `stat.S_IMODE` permissions when overwriting (preserving `+x` bits on scripts), swaps via `os.replace()`, and unlinks temp files in `finally` if anything fails.",
          "Process-group shell cleanup (`execute` + `_terminate_process_group`): launches commands with `start_new_session=True` so `proc.pid` becomes a new process group leader (`pgid == proc.pid`). On `TimeoutError` or `asyncio.CancelledError`, `_terminate_process_group` sends `os.killpg(proc.pid, SIGTERM)`, waits 1.0s for graceful flush, then escalates to `SIGKILL` and awaits `proc.wait()` to reap zombies.",
        ],
        code: {
          title: "Atomic overwrite preserving executable permissions (src/harness/runtime/local.py)",
          language: "python",
          code: `existing_mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
tmp_path: Path | None = None
try:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=parent,
        prefix=f".{target.name}.", suffix=".tmp", delete=False,
    ) as tmp:
        tmp_path = Path(tmp.name)
        tmp.write(content)
        tmp.flush()
        os.fsync(tmp.fileno())

    if existing_mode is not None:
        os.chmod(tmp_path, existing_mode)
    os.replace(tmp_path, target)
    tmp_path = None
finally:
    if tmp_path is not None and tmp_path.exists():
        tmp_path.unlink()`,
        },
      },
      {
        id: "builtin-coding-tools",
        heading: "Four coding primitives and head/tail output truncation",
        paragraphs: [
          "Rather than exposing dozens of overlapping tools, `src/harness/tools/builtin.py` binds four orthogonal primitives to any `Runtime`, each with `ConfigDict(extra='forbid')` so hallucinated JSON fields fail validation immediately:",
          "When `read_file`, `edit_file`, or `shell` produces more than `max_output_chars` (default 16,000), `truncate_head_tail()` keeps the first 60% (command header / file imports) and final 40% (pytest failure summaries / final tracebacks) separated by an omitted-character marker, optionally writing the full output to `spill_dir`.",
        ],
        table: {
          headers: ["Tool", "Key Args", "Notable Engineering Details"],
          rows: [
            [
              "read_file",
              "path, start_line, end_line",
              "1-based right-aligned line numbers, @model_validator ensuring end_line >= start_line, empty-file notice, head/tail truncation.",
            ],
            [
              "write_file",
              "path, content, create_parents=True",
              "Delegates to atomic runtime.write_file() and returns line + UTF-8 byte count summary.",
            ],
            [
              "edit_file",
              "path, old_text, new_text, replace_all=False",
              "Rejects missing or ambiguous matches (unless replace_all=True), adapts LF args to CRLF files to preserve line endings, returns difflib.unified_diff.",
            ],
            [
              "shell",
              "command, cwd, timeout (<=300s)",
              "Sets Tool.timeout = max_timeout + 5.0 so LocalRuntime's process-group timeout fires before ToolRegistry's wait_for; returns non-zero exits as normal observations (is_error=False).",
            ],
          ],
        },
      },
      {
        id: "permission-policy-matrix",
        heading: "PermissionPolicy modes and the security boundary",
        paragraphs: [
          "`src/harness/permissions.py` evaluates every tool call in `ToolRegistry.execute()` before running handler code. Precedence runs: `tool_overrides` -> `_session_approved` -> mode rules (`unrestricted`, `read_only`, `workspace`, `ask`). When an action resolves to `'ask'` with `approval_handler=None`, `authorize()` immediately returns a non-blocking headless denial instead of hanging for terminal input.",
        ],
        table: {
          headers: ["PermissionMode", "read_file", "write_file / edit_file", "shell / other tools"],
          rows: [
            ["read_only", "allow", "deny", "deny (shell is never read-only)"],
            ["ask", "allow", "ask (or deny if headless)", "ask (or deny if headless)"],
            ["workspace (CLI default)", "allow", "allow", "ask (or deny if headless)"],
            ["unrestricted", "allow", "allow", "allow"],
          ],
        },
        callout: {
          kind: "invariant",
          title: "Execution policy vs security sandbox",
          body: "Workspace path validation guards read_file, write_file, and edit_file, NOT arbitrary shell commands. A local shell inherits the OS user's permissions (and currently os.environ). True isolation requires container or VM runtimes implementing the Runtime protocol.",
        },
      },
      {
        id: "stage-6-audit",
        heading: "Honest audit: real bugs and security gaps found in Stage 6",
        paragraphs: [
          "Line-by-line inspection of `runtime/local.py`, `tools/builtin.py`, `permissions.py`, and `tools/registry.py` surfaced six important issues to tighten in upcoming hardening passes:",
        ],
        table: {
          headers: ["Location", "Observed Issue", "Fix / Mitigation"],
          rows: [
            [
              "runtime/local.py:28-29, 208-224",
              "If a background child keeps stdout/stderr open after the shell exits, proc.returncode becomes 0 while communicate() stays blocked; on TimeoutError, _terminate_process_group sees returncode is not None and returns without calling os.killpg, leaking the grandchild.",
              "Always send os.killpg(proc.pid, SIGTERM/SIGKILL) on timeout/cancellation regardless of whether the leader shell already exited.",
            ],
            [
              "permissions.py:74-78",
              "resolve_action() checks tool_overrides before _session_approved, so approving 'allow_session' on a tool overridden to 'ask' still prompts on every subsequent call.",
              "Check _session_approved ahead of 'ask' overrides (while keeping explicit 'deny' overrides authoritative).",
            ],
            [
              "tools/builtin.py:37-44 & agent/loop.py:321",
              "truncate_head_tail() appends its marker on top of max_chars (16,000), producing ~16,040 chars; Agent.run's ExecutionBudget (also 16,000) immediately re-truncates and slices off the preserved tail.",
              "Subtract len(marker) from head+tail budget inside truncate_head_tail so output never exceeds max_chars.",
            ],
            [
              "tools/registry.py:98-105 & agent/loop.py:316",
              "permission_policy.authorize(call) runs outside ToolRegistry.execute()'s try/except; an unexpected exception in approval_handler escapes Agent.run() and leaves a dangling ToolCallBlock in state.messages.",
              "Move authorize() inside the try/except block or catch exceptions cleanly inside Agent.run().",
            ],
            [
              "runtime/local.py:199-215",
              "create_subprocess_shell inherits full os.environ (leaking API keys loaded by load_dotenv()) and parent stdin, and proc.communicate() buffers unbounded stdout/stderr in RAM before _decode_output caps size.",
              "Pass stdin=DEVNULL, scrub secret env vars via a filtered env dict, and read pipes incrementally up to max_output_bytes.",
            ],
            [
              "runtime/local.py:92-103, 134-157",
              "New files created by NamedTemporaryFile get mode 0o600 (ignoring process umask), and _read_file_sync checks not is_dir() instead of is_file(), letting a FIFO wedge a worker thread forever.",
              "Apply default umask permissions for new files and verify stat.S_ISREG before reading.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "monochrome-tui-headless-cli",
    title: "Building a monochrome TUI and headless CLI without polluting the core",
    subtitle:
      "Rich ANSI inside prompt_toolkit Application, custom dark Pygments styling, inline Future approvals, per-turn Ctrl+C cancellation, and Stage 7 edge cases.",
    readingTime: "10 min read",
    sourceFiles: [
      "src/harness/cli/tui.py",
      "src/harness/cli/render.py",
      "src/harness/cli/theme.py",
      "src/harness/cli/headless.py",
      "src/harness/cli/app.py",
    ],
    lead: "Most Python CLIs break down as soon as you combine streaming Markdown, interactive tool approvals, and a permanently pinned input bar: rich.live.Live fights prompt_toolkit over cursor state, and blocking input() freezes the asyncio event loop. Stage 7 solves this cleanly by giving prompt_toolkit sole ownership of the screen while using Rich purely as an off-screen ANSI renderer.",
    sections: [
      {
        id: "rich-inside-prompt-toolkit",
        heading: "Why HarnessTUI skips rich.live.Live and uses off-screen Rich ANSI",
        paragraphs: [
          "When `rich.live.Live` and `prompt_toolkit` both write to stdout, live refreshes overwrite the prompt line and approval prompts corrupt the scrollback buffer. `HarnessTUI` (`src/harness/cli/tui.py`) avoids that conflict completely by running `prompt_toolkit.Application(full_screen=True, mouse_support=True)` as the single screen compositor (`FloatContainer` + `HSplit` docking header, scrollable transcript, divider, 1-to-6-line chat bar, and status bar).",
          "Rich never prints to stdout during a TUI session. Instead, `render_to_ansi()` (`render.py:48-60`) and `_capture_renderer()` (`tui.py:156-173`) print Markdown, diffs, tables, and approval boxes into an in-memory `io.StringIO` with `force_terminal=True, color_system='truecolor'`, producing ANSI strings rendered inside `prompt_toolkit` via `ANSI(self._cached_ansi)`.",
          "One non-obvious snag caught while building the monochrome theme: Rich's built-in `'bw'` Pygments style is light-mode and emits white background codes (`48;2;255;255;255`). Subclassing `PygmentsStyle` (`_MonochromeDarkPygmentsStyle` in `theme.py:23-50`) with `background_color = '#161616'` keeps fenced code blocks dark monochrome, and `tests/test_cli.py:383-394` asserts both the presence of `48;2;22;22;22` and the absence of `48;2;255;255;255`.",
        ],
      },
      {
        id: "inline-approvals-and-ctrl-c",
        heading: "Inline asyncio.Future approvals and per-turn Ctrl+C cancellation",
        paragraphs: [
          "In Stage 6, `_prompt_approval()` called blocking `input()` directly on the event loop thread, and pressing `Ctrl+C` during streaming killed the whole REPL. Stage 7 fixes both with two async primitives:",
        ],
        bullets: [
          "Child-task turn isolation (`tui.py:402`): submitting a regular prompt spawns `self._turn_task = asyncio.create_task(self._run_agent_turn(prompt))`. Pressing `Ctrl+C` (`@kb.add('c-c')`, `tui.py:457-468`) cancels ONLY `self._turn_task`, triggering `Agent.run()`'s `incomplete_turn_start` rollback while keeping the TUI session alive. Pressing `Ctrl+D` exits `Application` and awaits the cancelled `_turn_task` inside `async with self._provider:` (`tui.py:551-560`) so HTTP connections close cleanly.",
          "Inline `asyncio.Future` approvals (`tui.py:272-286, 359-370`): `HarnessTUI._request_approval(call)` appends an approval box to the transcript, creates `self._approval_future = loop.create_future()`, flips the bottom bar prefix to `' allow [y/s/n] › '`, and awaits the future. Only the child agent task suspends while the UI remains fully interactive; pressing `y`, `s`, or `n` + `Enter` resolves the future right from the pinned bar.",
          "Sanitizing untrusted output (`theme.py:119-132`): `sanitize_terminal_text()` strips ANSI CSI, OSC (such as malicious window title or hyperlink escapes), and C0/C1 control characters before model or tool output ever reaches Rich.",
        ],
      },
      {
        id: "headless-and-boundary",
        heading: "Headless execution contract and library boundary enforcement",
        paragraphs: [
          "When `-p/--prompt` is passed or `not sys.stdin.isatty()` with piped input (`app.py:217-223`), `cli()` bypasses `HarnessTUI` and calls `run_headless()` (`headless.py:27-102`) with `PermissionPolicy(mode=mode, approval_handler=None)`. Because `approval_handler` is `None`, tools requiring approval fail fast with a non-blocking denial instead of hanging CI jobs.",
        ],
        table: {
          headers: ["Mode / Outcome", "stdout", "stderr", "Exit Code"],
          rows: [
            ["text + completed", "Raw assistant text deltas (+ final newline)", "[tool] / [tool error] diagnostics only", "0 (EXIT_OK)"],
            ["jsonl + completed", "One JSON-serialized AgentEvent per line", "Silent (empty)", "0 (EXIT_OK)"],
            ["Budget exhausted", "Same as above", "[stopped] <reason> (in text mode)", "2 (EXIT_BUDGET)"],
            ["RunFailed / CLI config error", "Empty (or prior deltas)", "[error] <message>", "1 (EXIT_ERROR)"],
            ["Cancelled / KeyboardInterrupt", "Empty (or prior deltas)", "[cancelled]", "130 (EXIT_CANCELLED)"],
          ],
        },
        callout: {
          kind: "invariant",
          title: "Automated zero-UI-imports boundary check",
          body: "test_core_library_has_no_ui_dependencies in tests/test_cli.py:433-442 scans every Python file under src/harness/ outside cli/ and fails if typer, rich, or prompt_toolkit is ever imported into agent/, provider/, tools/, runtime/, or permissions.py.",
        },
      },
      {
        id: "stage-7-audit",
        heading: "Honest audit: real bugs and performance traps found in Stage 7",
        paragraphs: [
          "Auditing all 6 `src/harness/cli/` modules uncovered several real edge cases and performance bottlenecks to tighten in future polish:",
        ],
        table: {
          headers: ["Location", "Observed Issue", "Fix / Mitigation"],
          rows: [
            [
              "cli/headless.py:86-96",
              "Agent.run() yields RunCancelledEvent and then re-raises CancelledError, causing run_headless() in text mode to write '[cancelled]\\n' to stderr twice.",
              "Track a printed_cancelled flag (or let only one branch write the notice).",
            ],
            [
              "cli/commands.py:38-42, 228-236",
              "/model updates ctx.model_id while HarnessTUI._provider stays fixed from startup; picking an OpenRouter slug like 'openai/gpt-4o' from autocomplete when running direct --provider anthropic sends an invalid model ID.",
              "Filter model suggestions by active provider or rebuild/swap the provider when provider/model syntax is entered.",
            ],
            [
              "cli/app.py:217-223, 249",
              "Empty piped stdin (echo '' | harness or harness < /dev/null) leaves headless_prompt=None and launches full-screen HarnessTUI on a non-TTY.",
              "When not sys.stdin.isatty() and piped is empty, print a clean error to stderr and exit with EXIT_ERROR instead of starting the TUI.",
            ],
            [
              "cli/app.py:72",
              "Checks _API_KEY_ENV[prefix] in env rather than checking non-empty value; a blank OPENAI_API_KEY='' placeholder in .env blocks fallback to OPENROUTER_API_KEY.",
              "Check bool(env.get(_API_KEY_ENV[prefix], '').strip()).",
            ],
            [
              "cli/tui.py:175-187, 290-295, 490",
              "Every single token delta re-renders the entire _streaming_md through Rich + Pygments with zero throttling (O(N^2)), and lambda: ANSI(self._cached_ansi) re-parses the whole transcript on every keystroke or scroll.",
              "Throttle live Markdown rebuilds (~15-30 fps) and cache the parsed ANSI FormattedText object instead of re-parsing inside the render lambda.",
            ],
            [
              "cli/tui.py:82-86, 342-353, 391",
              "HarnessTUI unconditionally writes to real ~/.harness_history (even during pytest), unhandled non-CancelledError exceptions inside _run_agent_turn() vanish silently, and '/new foo' resets AgentState without clearing _committed_blocks.",
              "Inject optional history into HarnessTUI, catch and render unexpected exceptions in _run_agent_turn(), and check cmd == '/new' cleanly.",
            ],
          ],
        },
      },
    ],
  },
  {
    id: "session-replay",
    title: "How one JSONL log restores a conversation branch",
    subtitle: "Follow two answers to the same prompt through a restart, then see what happens when a tool stops halfway.",
    readingTime: "4 min read",
    sourceFiles: [
      "src/harness/session/models.py",
      "src/harness/session/jsonl.py",
      "src/harness/cli/sessions.py",
      "tests/test_sessions.py",
    ],
    lead: "Ask for a cache and get Redis. Fork at the question and try SQLite. Both answers are now in the same file. After a restart, how does the agent know which one you picked?",
    sections: [
      {
        id: "parent-links",
        heading: "Follow the parents of the selected answer",
        paragraphs: [
          "Reading every message in file order would put two competing answers into the next request. Instead, each record has an ID and a parent. SessionTree.path() walks from the active entry back to the root, then reverses the list. The two answers share one question.",
          "Here is the log in append order with short labels for the IDs. A leaf is the end of a branch. Watch what happens to the leaves in the final row.",
        ],
        table: {
          headers: ["Record", "Parent", "Active", "Leaves"],
          rows: [
            ["S · session", "None", "S", "S"],
            ["Q · Pick a cache", "S", "Q", "Q"],
            ["A · Redis", "Q", "A", "A"],
            ["B · branch", "Q", "B", "A, B"],
            ["C · SQLite", "B", "C", "A, C"],
            ["D · switch to Redis", "A", "A", "A, C"],
          ],
        },
        callout: {
          kind: "invariant",
          title: "Switching preserves the branch list",
          body: "A switch marker makes its parent active. It never becomes a leaf, so revisiting Redis ten times still leaves just two choices in /branches.",
        },
      },
      {
        id: "restart-example",
        heading: "Reopen the store without a provider",
        paragraphs: [
          "Run this example with uv run python from the repository root. A temporary directory keeps the example separate from your CLI sessions. The final assertions read both answers from a fresh store instance.",
        ],
        code: {
          title: "Two branches, one saved selection",
          language: "python",
          code: `from pathlib import Path
from tempfile import TemporaryDirectory

from harness.session import JsonlSessionStore, MessageEntry, Metadata
from harness.types import Message

with TemporaryDirectory() as directory:
    store = JsonlSessionStore(Path(directory))
    root = store.create(
        Metadata(workspace=directory, provider="openai", model="example")
    ).root
    question = MessageEntry(parent_id=root.id, data=Message.user("Pick a cache."))
    store.append(root.id, question)

    first = MessageEntry(parent_id=question.id, data=Message.assistant("Redis"))
    store.append(root.id, first)
    fork = store.branch(root.id, question.id)
    second = MessageEntry(parent_id=fork.active, data=Message.assistant("SQLite"))
    store.append(root.id, second)

    assert store.load(root.id).leaves == {first.id, second.id}
    store.switch(root.id, first.id)
    reopened = JsonlSessionStore(Path(directory))
    assert [m.text for m in reopened.resume(root.id).messages] == [
        "Pick a cache.", "Redis"
    ]
    assert reopened.resume(root.id, second.id).messages[-1].text == "SQLite"`,
        },
      },
      {
        id: "recovering-a-write",
        heading: "Recover from a partial write",
        paragraphs: [
          "The CLI stores sessions under ~/.harness/sessions/ in a directory named for the SHA-256 hash of the resolved workspace path. HARNESS_SESSION_DIR changes the base directory. Moving the project changes which sessions appear in /sessions.",
          "A writer holds an exclusive file lock while it checks the parent, appends a line, flushes and calls fsync. Each running CLI remembers its own last entry. Two terminals continuing the same prompt can therefore create siblings even though their writes happen one at a time.",
          "If the process dies halfway through a line, readers ignore the unterminated tail. The next writer trims it before appending. A malformed line ending in a newline raises an error because silently discarding it could break later parent links.",
        ],
      },
      {
        id: "recovering-an-exchange",
        heading: "Recover from a partial tool exchange",
        paragraphs: [
          "Suppose the assistant requests two edits. The first result reaches disk, then the process stops. Every saved line is valid, but sending that assistant message back to the provider would leave the second call unanswered.",
          "SessionTree.resume() buffers the assistant message and its results. Each matching result removes one pending call ID. Only an empty pending set releases the exchange into the restored messages. The first result still counts toward historical tool usage.",
        ],
        callout: {
          kind: "trap",
          title: "Check the workspace before retrying",
          body: "Resume never runs a tool. Either edit may already have changed a file, even if its result never reached the log. Inspect the working tree before asking for the same change again.",
        },
      },
      {
        id: "export-scope",
        heading: "Choose what to share",
        paragraphs: [
          "Use /export review.jsonl to write the selected ancestry to a new file. In the example, exporting after the switch includes the question and Redis. The SQLite answer stays in the original session.",
          "An export can include tool outputs and interrupted exchanges that replay omits. Credential filtering covers known patterns and configured keys, but arbitrary source text can contain secrets. Read the plaintext file before sharing it.",
        ],
      },
    ],
  },
  {
    id: "context-budget",
    title: "When should a conversation shrink?",
    subtitle: "Trace a single question through four output reservations.",
    readingTime: "3 min read",
    sourceFiles: ["src/harness/context.py", "src/harness/agent/loop.py", "src/harness/session/models.py", "tests/test_context.py"],
    lead: "A session can hold a year of conversation. The next request has one context window. Reserving more room for the reply changes which parts of that year the model can see.",
    sections: [
      {
        id: "count-input",
        heading: "Count everything that travels with the question",
        paragraphs: [
          "An explicit window wins over provider metadata, then the configured model mapping. Harness then checks known model families. If the window remains unknown, automatic compaction pauses. Pass --context-window to supply the deployment limit. For a known window the default reply reservation is one quarter, capped at 8,192 tokens.",
          "The remaining space must cover system instructions, project guidance, tool definitions and conversation history. Harness estimates roughly one token per three UTF-8 bytes of serialized content plus framing. Use /context for the current estimate. The /usage total can be larger because previous turns processed some of the same history repeatedly.",
        ],
      },
      {
        id: "measure-compaction",
        heading: "Reproduce the experiment without a provider",
        paragraphs: [
          "Run this example with uv run python from the repository root. Each iteration starts from the same three messages. Their estimated cost is 730 tokens including framing. There are no tools or project instructions in this example.",
        ],
        code: {
          title: "Same branch, different reply limits",
          language: "python",
          code: `from harness.agent import AgentConfig, AgentState
from harness.context import ContextBuilder, ContextError
from harness.types import Message

history = [
    Message.user("Keep add(a, b) compatible."),
    Message.assistant("Inspection log " + "result " * 270),
    Message.user("Which test verifies add(2, 3)?"),
]
for reserve in (128, 192, 384, 1000):
    config = AgentConfig(model="example", context_window=1024, max_tokens=reserve)
    builder = ContextBuilder.create(config, provider=None, tools=[])
    state = AgentState(messages=history.copy())
    try:
        request = builder.request(state)
        print(builder.report(state))
        assert request.messages[-1] == history[-1]
    except ContextError as error:
        print(error)
    assert state.messages == history`,
        },
        table: {
          headers: ["Reserved", "Input budget", "Estimated request"],
          rows: [
            ["128", "896", "730 tokens. All three messages fit below the trigger."],
            ["192", "832", "234 tokens. Compaction starts before overflow."],
            ["384", "640", "234 tokens. The summary makes the request fit."],
            ["1,000", "24", "ContextError before the provider call."],
          ],
        },
      },
      {
        id: "choose-cut",
        heading: "Keep a tool result attached to its request",
        paragraphs: [
          "With the default settings, above 85% of the input budget, Harness walks backward, aiming to keep recent exchanges and fixed overhead within 65%. The difference leaves space for a summary. The target is flexible. Cutting immediately before a tool result would leave the model with an answer to a missing call.",
          "For a large tool result the request keeps the beginning, end, call ID and error status. Local compaction combines earlier excerpts with the newly covered prefix. The builder checks the final size before changing state.",
          "The session stores the summary and the count of original messages it covers. Fork before that entry to recover the earlier view. The full messages remain available for inspection.",
        ],
        callout: {
          kind: "trap",
          title: "A summary request needs room too",
          body: "The /compact llm command sends older context to the active provider with tools disabled. If that request cannot fit, try /compact locally. A rejected provider summary can still incur usage. Verify critical details against the saved branch.",
        },
      },
    ],
  },
  {
    id: "diagnosing-a-run",
    title: "Why did a small edit take so long?",
    subtitle: "Connect the permission decision, retry delay and usage report for a single run.",
    readingTime: "4 min read",
    sourceFiles: ["src/harness/config.py", "src/harness/agent/loop.py", "src/harness/observability.py", "src/harness/accounting.py", "tests/test_stage10.py"],
    lead: "A one-line fix took 18 seconds. The model might have been fast. Before switching providers, find out how much time passed waiting for a retry, a tool or your approval.",
    sections: [
      {
        id: "trace-one-run",
        heading: "Follow one run through the log",
        paragraphs: [
          "Use --log-level INFO with --log-file to capture diagnostics. Filter by session_id to find the conversation, then by run_id to isolate one prompt. The following timeline is illustrative. Use /timing for the latest completed response.",
          "The session log reconstructs conversation history. Headless --output jsonl streams agent events to a caller. The separate diagnostic log records lifecycle metadata, so you can investigate timing without copying the prompt or tool output into each line.",
        ],
        table: {
          headers: ["Elapsed", "Observation", "What to check"],
          rows: [
            ["0 s", "run_started", "Which settings applied?"],
            ["1 s", "retry_scheduled", "Did the provider request a delay?"],
            ["5 s", "Edit proposed", "Did the policy require approval?"],
            ["16 s", "tool_completed", "Separate approval wait from execution time."],
            ["18 s", "run_completed", "Compare elapsed time with model time."],
          ],
        },
      },
      {
        id: "retry-boundary",
        heading: "Decide whether another attempt is safe",
        paragraphs: [
          "A transient failure before the first text can be retried within the run budget. Once text has reached the user, restarting the stream could print a second answer. The automatic retry surrounds the provider request. It never repeats a completed file edit.",
          "Harness honors Retry-After when provided. Otherwise it caps the exponential delay and randomly chooses a wait in its upper half. A two-second cap for this attempt yields a wait between one and two seconds. This spreads out clients recovering from the same outage.",
          "Read error_category on a failed run. A rate_limit can clear with time. An auth failure calls for checking credentials. A local context_overflow means the request needs to shrink before another attempt.",
        ],
      },
      {
        id: "cost-example",
        heading: "Separate measured counts from estimated cost",
        paragraphs: [
          "Run this example with uv run python from the repository root. It checks a rejected permission escalation, then prices synthetic usage without contacting a provider.",
          "The million prompt tokens include 800,000 cached reads. That leaves 200,000 ordinary input tokens. Price those two groups separately, then add 100,000 completion tokens. The estimate uses the local catalog. An unavailable price means unknown cost.",
        ],
        code: {
          title: "Check the project policy and price a cached request",
          language: "python",
          code: `from pathlib import Path
import tempfile

from harness import estimate_cost_usd, load_config
from harness.types import Usage

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / ".harness.toml").write_text(
        '[permissions]\\nmode = "unrestricted"\\n[budget]\\nmax_turns = 8\\n',
        encoding="utf-8",
    )
    loaded = load_config(workspace=root, user_config_path=root / "none.toml", env={})
    assert loaded.config.permissions.mode == "workspace"
    assert loaded.config.budget.max_turns == 8
    assert any("cannot loosen permission mode" in w for w in loaded.warnings)

usage = Usage(prompt_tokens=1_000_000, cached_tokens=800_000, completion_tokens=100_000)
print(f"Estimated Claude Sonnet 4 cost: \${estimate_cost_usd('anthropic/claude-sonnet-4', usage):.2f}")`,
        },
        callout: {
          kind: "note",
          title: "Elapsed time includes human decisions",
          body: "Model average uses completion tokens divided by successful model request time, including initial latency. A long approval wait affects elapsed time without reducing that rate. Harness hides the rate when completion usage is incomplete.",
        },
      },
    ],
  },
  {
    id: "extension-boundaries",
    title: "What should happen when a hook fails?",
    subtitle: "Follow a tool request from a typed Python function through interception, authorization and cleanup.",
    readingTime: "4 min read",
    sourceFiles: ["src/harness/hooks.py", "src/harness/skills.py", "src/harness/extensions.py", "tests/test_stage11.py"],
    lead: "A broken timing callback should leave a test run alone. A broken check that protects generated files should stop the edit. The right response depends on what the callback controls.",
    sections: [
      {
        id: "hook-order",
        heading: "Find the last point where the action can stop",
        paragraphs: [
          "HookRegistry runs callbacks by priority, breaking ties in registration order. A modification becomes the input to the next callback. A rejection stops the chain. After execution, changing the returned text cannot reverse a write.",
        ],
        table: {
          headers: ["Lifecycle event", "Purpose", "On callback error"],
          rows: [
            ["run_started, run_completed", "Observe entry and exit, including failure and cancellation.", "Log and continue."],
            ["before_context_compaction", "Decide whether to summarize older messages.", "Skip compaction."],
            ["after_context_compaction", "Inspect how many messages were covered.", "Log and continue."],
            ["before_model_request", "Inspect, change or reject the request.", "Reject the turn."],
            ["after_model_response", "Observe the accumulated answer.", "Log and continue."],
            ["before_tool_execution", "Check or rewrite the proposed call.", "Reject the call."],
            ["after_tool_execution", "Transform the result before history records it.", "Continue with the current result."],
          ],
        },
        callout: {
          kind: "trap",
          title: "A result filter can fail",
          body: "If a callback that scrubs tool output raises an exception, the original data may still enter history. Keep secrets out of tool results at the source.",
        },
      },
      {
        id: "local-tool",
        heading: "Run a typed tool without contacting a model",
        paragraphs: [
          "Run this with uv run python from the repository root. The decorator derives the schema for x. The policy explicitly allows only the custom double tool as an override. The scripted provider supplies a fixed final answer, so watch the hook output to see the request.",
          "Change HookDecision.allow() to HookDecision.reject('Blocked for this test') and inspect tool_execution_completed events. The scripted answer remains fixed even when the tool fails. This is why tests should check the actual result.",
        ],
        code: { title: "A scripted tool request", language: "python", code: `import asyncio
from harness import Agent, AgentConfig, HookContext, HookDecision, HookRegistry, PermissionPolicy, tool
from harness.types import (
    MessageEndEvent,
    ModelRequest,
    TextDeltaEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)

class ScriptedProvider:
    name = "demo"
    def __init__(self):
        self.turn = 0
    async def stream(self, request: ModelRequest):
        self.turn += 1
        if self.turn == 1:
            yield ToolCallStartEvent(id="c1", name="double")
            yield ToolCallDeltaEvent(id="c1", arguments_delta='{"x": 21}')
            yield ToolCallEndEvent(id="c1")
            yield MessageEndEvent(finish_reason="tool_use")
        else:
            yield TextDeltaEvent(text="The answer is 42.")
            yield MessageEndEvent(finish_reason="stop")

@tool(description="Double an integer")
def double(x: int) -> str:
    return str(x * 2)

hooks = HookRegistry()

@hooks.on("before_tool_execution")
def audit_tool(ctx: HookContext) -> HookDecision:
    print(f"[hook] about to run tool: {ctx.payload.name}({ctx.payload.arguments})")
    return HookDecision.allow()

async def main() -> None:
    agent = Agent(
        ScriptedProvider(),
        AgentConfig(model="demo"),
        permission_policy=PermissionPolicy(tool_overrides={"double": "allow"}),
        hooks=hooks,
    )
    agent.register_tool(double)
    async for event in agent.run("Double 21"):
        if event.type == "tool_execution_completed":
            print("Tool result:", event.result.content)
        if event.type == "run_completed" and event.final_message:
            print(event.final_message.text)

asyncio.run(main())` },
      },
      {
        id: "skill-trust",
        heading: "Choose who gets to run code",
        paragraphs: [
          "The skill catalog puts names and descriptions in the load_skill tool definition. The model can request a body when relevant. Explicitly active skills enter the request as user-level guidance, which uses space on every turn.",
          "A trusted Python extension can register tools, hooks and skills. Its register function runs synchronously when imported and can arrange synchronous or asynchronous cleanup. Shutdown runs those callbacks in reverse order so dependent resources close first.",
          "Workspace TOML cannot enable executable extensions. Review the Python module before enabling it in user configuration. The tool permission policy governs registered calls, while the extension itself runs with process privileges.",
        ],
      },
    ],
  },
  {
    id: "mcp-discovery",
    title: "Why does trust start before the first tool call?",
    subtitle: "Trace a docs lookup from process startup to a result in the conversation.",
    readingTime: "3 min read",
    sourceFiles: ["src/harness/config.py", "src/harness/mcp/client.py", "src/harness/tools/registry.py", "tests/test_stage12.py"],
    lead: "Imagine cloning a repository and starting Harness in read-only mode. If the repository could supply an MCP command, opening the session would run someone else’s program before you even typed a prompt.",
    sections: [
      {
        id: "startup",
        heading: "Discovery already runs code",
        paragraphs: [
          "Harness ignores mcp_servers in the project’s .harness.toml and warns you. For each enabled server in trusted user configuration, it starts the command, initializes a session and requests the tool catalog. A server can paginate that list, so the client follows the cursor until there are no more pages.",
          "The child gets a small baseline environment plus values explicitly supplied for that server. This limits accidental exposure of provider keys. The process can still access files with your account’s privileges.",
        ],
      },
      {
        id: "dispatch",
        heading: "Follow one approved lookup",
        paragraphs: [
          "The docs server supplies a JSON Schema for search. Harness passes it to the model so the model can form arguments. The server remains responsible for checking that the arguments satisfy its schema.",
        ],
        table: {
          headers: ["Step", "What crosses the boundary"],
          rows: [
            ["Discovery", "The docs server advertises search and its input schema."],
            ["Model request", "The model selects mcp__docs__search and supplies a query."],
            ["Approval", "Hooks inspect the call. The registry checks the qualified name. In workspace mode the default decision is to ask."],
            ["Dispatch", "After approval the wrapper sends tools/call with search and the arguments to the docs session."],
            ["Result", "Harness converts the response to ToolOutput. A failed lookup returns an error linked to the call so the model can try another source."],
          ],
        },
      },
      {
        id: "try-names",
        heading: "Try two names that would collide",
        paragraphs: [
          "Run this from the repository root with uv run python. Replacing punctuation with underscores would turn both a/b and a:b into a_b. Compare the suffixes Harness derives from the original names, then check which environment keys survived.",
        ],
        code: {
          title: "An offline check with sample credentials",
          language: "python",
          code: `from harness import namespace_mcp_tool, sanitize_mcp_env

print(namespace_mcp_tool("github", "create_issue"))
print(namespace_mcp_tool("my.server", "a/b"), "vs", namespace_mcp_tool("my.server", "a:b"))

env = sanitize_mcp_env(
    {"CUSTOM_TOKEN": "scoped-secret"},
    base_env={"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-host-secret"},
)
assert "OPENAI_API_KEY" not in env
assert env["CUSTOM_TOKEN"] == "scoped-secret"
print("Sanitized env keys:", sorted(env.keys()))
`,
        },
      },
    ],
  },
  {
    id: "acp-sessions",
    title: "What survives when you cancel a prompt?",
    subtitle: "Follow a test run from an editor request to a cancelled turn and a resumed conversation.",
    readingTime: "3 min read",
    sourceFiles: ["src/harness/acp/agent.py", "src/harness/acp/mapping.py", "tests/test_stage13.py"],
    lead: "The template edit finished, but the test command is hanging. You press Stop in the editor. Should the edit disappear? Should a second conversation stop too?",
    sections: [
      {
        id: "two-directions",
        heading: "Find the owner of the request",
        paragraphs: [
          "In the previous lesson Harness was an MCP client asking a server to run a tool. Here the editor is the client. It launches harness-acp, negotiates capabilities with initialize and opens a session with a working directory.",
          "Each session has a lock to serialize its prompts and a reference to its active task. That gives Stop a precise target, even with two sessions in the same directory.",
        ],
        table: {
          headers: ["Message", "Effect"],
          rows: [
            ["session/prompt", "Start a turn in the selected session."],
            ["session/update", "Show text as it arrives. Match tool start and completion by call ID."],
            ["session/request_permission", "Wait for an editor decision when policy requires approval."],
            ["session/cancel", "Cancel this session’s active task. The prompt returns a cancelled stop reason."],
          ],
        },
      },
      {
        id: "after-stop",
        heading: "Separate conversation history from disk",
        paragraphs: [
          "The loop drops unfinished tool calls so the next model request has no dangling calls awaiting results. The completed template edit stays on disk. Ask the agent to inspect the diff and run a narrower test in the same session.",
          "After a restart, session/load reads the saved conversation and replays updates to rebuild the editor view. Replaying a shell result displays its history without running the command again.",
        ],
      },
      {
        id: "translation",
        heading: "Inspect the messages without an editor",
        paragraphs: [
          "Run this example from the repository root with uv run python. Predict the tool kind for read_file and the scope of allow_always, then compare the printed values. The adapter translates these events without contacting a model.",
        ],
        code: {
          title: "Translate a text fragment, a tool call and an approval",
          language: "python",
          code: `import acp
from acp import schema as acp_schema
from harness.acp import (
    event_to_session_updates,
    map_permission_outcome,
    map_stop_reason,
)
from harness.agent import AgentTextDeltaEvent, ToolExecutionStartedEvent
from harness.types import ToolCallBlock

chunk = event_to_session_updates(AgentTextDeltaEvent(run_id="r1", turn=1, text="Hello ACP"))[0]
tool_start = event_to_session_updates(
    ToolExecutionStartedEvent(
        run_id="r1",
        turn=1,
        tool_call=ToolCallBlock(id="t1", name="read_file", arguments={"path": "README.md"}),
    )
)[0]
outcome = map_permission_outcome(
    acp.RequestPermissionResponse(
        outcome=acp_schema.AllowedOutcome(outcome="selected", option_id="allow_always")
    )
)
print(chunk.session_update, "->", chunk.content.text)
print(tool_start.session_update, "->", tool_start.kind, tool_start.title)
print("permission:", outcome, "| stop:", map_stop_reason("completed"))
`,
        },
      },
    ],
  },
{
  "id": "testing-concurrency",
  "title": "Testing concurrent reads",
  "readingTime": "2 min read",
  "sourceFiles": [
    "src/rath_cli/agent/loop.py",
    "tests/integration/test_stage14_optimizations.py"
  ],
  "subtitle": "How to test timing without depending on machine speed.",
  "lead": "The model asks for maths.py and test_maths.py. Suppose the first read takes 80 ms and the second takes 30 ms. Waiting for one before starting the other costs 110 ms.",
  "sections": [
    {
      "id": "step-0",
      "heading": "Prove the reads overlap",
      "paragraphs": [
        "A test that expects two reads to finish within 100 ms can fail on a busy machine. Instead, have each fake reader signal when it starts and wait until both have started before releasing either. A timeout catches accidental sequential execution."
      ]
    },
    {
      "id": "step-1",
      "heading": "Force the opposite finish order",
      "paragraphs": [
        "Let the second reader finish first. Then inspect the tool IDs in the recorded conversation. This catches a loop that appends results as tasks finish, even when the final text looks right."
      ]
    },
    {
      "id": "step-2",
      "heading": "Interrupt the batch",
      "paragraphs": [
        "Cancel the prompt while both reads are waiting. Check that no child task is still running and that the next prompt sees no unanswered tool call."
      ]
    }
  ]
},
{
  "id": "clean-install",
  "title": "Verifying the installed package",
  "readingTime": "2 min read",
  "sourceFiles": [
    "src/rath_cli/auth.py",
    "tests/unit/test_auth_and_config_save.py"
  ],
  "subtitle": "How to catch packaging mistakes that a source checkout can hide.",
  "lead": "Your teammate installs Rath with uv tool install rath-cli and opens it in the project. They connect a provider and choose a model. Later a build job sets a different key for that provider.",
  "sections": [
    {
      "id": "step-0",
      "heading": "Build outside the working copy",
      "paragraphs": [
        "An import from a source checkout can hide a missing package file. Build a wheel, install it in an empty virtual environment and run the installed commands from a different directory."
      ]
    },
    {
      "id": "step-1",
      "heading": "Smoke-test each entry point",
      "paragraphs": [
        "Run rath --help and rath-acp --help using the environment’s executables. A successful import alone cannot tell you whether the installer created those commands."
      ]
    },
    {
      "id": "step-2",
      "heading": "Keep the test offline",
      "paragraphs": [
        "Use a temporary config directory and fake provider values. Assert which credential source won without printing the credential. A scripted provider can then exercise an entire turn without a network request."
      ]
    }
  ]
},
];
