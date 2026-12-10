export interface PipelineStep {
  step: number;
  label: string;
  wireBytes: string;
  decodedText: string;
  parserBufferBefore: string;
  parserBufferAfter: string;
  parserDataLines: string[];
  emittedEvent: string | null;
  payloadResult: string;
  cliOutput: string;
  completedFlag: boolean;
  explanation: string;
}

export const PIPELINE_TRACE: PipelineStep[] = [
  {
    step: 1,
    label: "OpenRouter keep-alive comment",
    wireBytes: 'b": OPENROUTER PROCESSING\\n\\n"',
    decodedText: '": OPENROUTER PROCESSING\\n\\n"',
    parserBufferBefore: '""',
    parserBufferAfter: '""',
    parserDataLines: [],
    emittedEvent: null,
    payloadResult: "Not called (no SSEEvent emitted)",
    cliOutput: "(no output yet)",
    completedFlag: false,
    explanation:
      "During slow time-to-first-token or reasoning phases, OpenRouter sends SSE comments starting with ':' to keep TCP proxies and read timeouts alive. feed_line() returns None on comments, and the trailing blank line calls _dispatch() with empty _data_lines, emitting nothing.",
  },
  {
    step: 2,
    label: "Empty role announcement delta",
    wireBytes:
      'b\'data: {"choices": [{"delta": {"role": "assistant", "content": ""}, "finish_reason": null}]}\\n\\n\'',
    decodedText:
      '\'data: {"choices": [{"delta": {"role": "assistant", "content": ""}, "finish_reason": null}]}\\n\\n\'',
    parserBufferBefore: '""',
    parserBufferAfter: '""',
    parserDataLines: [],
    emittedEvent:
      'SSEEvent(data=\'{"choices": [{"delta": {"role": "assistant", "content": ""}, "finish_reason": null}]}\')',
    payloadResult: "(None, False)",
    cliOutput: "(no output yet)",
    completedFlag: false,
    explanation:
      "Many OpenAI-compatible servers emit an opening frame that announces role='assistant' with an empty content string. SSEParser dispatches the event, and parse_stream_payload returns (None, False) because content == '' is filtered out before yielding to the consumer.",
  },
  {
    step: 3,
    label: "Split CRLF chunk (trailing '\\r' hold-back)",
    wireBytes:
      'b\'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\\r\'',
    decodedText:
      '\'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\\r\'',
    parserBufferBefore: '""',
    parserBufferAfter:
      '\'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\\r\'',
    parserDataLines: [],
    emittedEvent: null,
    payloadResult: "Not called (waiting for possible '\\n')",
    cliOutput: "(no output yet)",
    completedFlag: false,
    explanation:
      "TCP segmentation can slice a CRLF (\\r\\n) sequence right between \\r and \\n. Because cr_idx == len(self._buffer) - 1, SSEParser breaks out of its loop without consuming the trailing \\r. Eagerly consuming it would make the next chunk's leading \\n look like a blank line and dispatch prematurely.",
  },
  {
    step: 4,
    label: "Second half of CRLF completes the token",
    wireBytes: 'b"\\n\\r\\n"',
    decodedText: '"\\n\\r\\n"',
    parserBufferBefore: '\'data: {"choices": [...]}\\r\'',
    parserBufferAfter: '""',
    parserDataLines: [],
    emittedEvent:
      'SSEEvent(data=\'{"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\')',
    payloadResult: '("Hello", False)',
    cliOutput: "Hello",
    completedFlag: false,
    explanation:
      "Appending '\\n\\r\\n' pairs the held '\\r' with '\\n' into one clean CRLF terminator, parses the data field, and then consumes the second '\\r\\n' as the blank-line dispatch trigger. LLMClient.stream() yields 'Hello' and cli.py prints it immediately with flush=True.",
  },
  {
    step: 5,
    label: "Final text delta carrying finish_reason",
    wireBytes:
      'b\'data: {"choices": [{"delta": {"content": " world"}, "finish_reason": "stop"}]}\\n\\n\'',
    decodedText:
      '\'data: {"choices": [{"delta": {"content": " world"}, "finish_reason": "stop"}]}\\n\\n\'',
    parserBufferBefore: '""',
    parserBufferAfter: '""',
    parserDataLines: [],
    emittedEvent:
      'SSEEvent(data=\'{"choices": [{"delta": {"content": " world"}, "finish_reason": "stop"}]}\')',
    payloadResult: '(" world", True)',
    cliOutput: "Hello world",
    completedFlag: true,
    explanation:
      "parse_stream_payload sees finish_reason == 'stop' (not None) and returns (' world', True). LLMClient sets completed = True and yields ' world'. Setting completed here guarantees streams that omit a trailing [DONE] sentinel still pass EOF validation.",
  },
  {
    step: 6,
    label: "Trailing usage chunk and [DONE] sentinel",
    wireBytes:
      'b\'data: {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}\\n\\ndata: [DONE]\\n\\n\'',
    decodedText:
      '\'data: {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}\\n\\ndata: [DONE]\\n\\n\'',
    parserBufferBefore: '""',
    parserBufferAfter: '""',
    parserDataLines: [],
    emittedEvent: "SSEEvent(data='{\"choices\": [], ...}') then SSEEvent(data='[DONE]')",
    payloadResult: "(None, False), then [DONE] breaks loop",
    cliOutput: "Hello world (saved to messages)",
    completedFlag: true,
    explanation:
      "The usage-only event has an empty choices list and returns (None, False). Next, event.data.strip() == '[DONE]' triggers completed = True and breaks out of the SSE loop. Nested aclosing() tears down iter_sse_events() and closes the HTTP response; cli.py enters else and appends the full assistant message.",
  },
];
