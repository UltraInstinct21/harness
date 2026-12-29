"""Tests for the OpenAI-compatible provider adapter.

Layout mirrors the module:
  1. message_to_openai      (Job A: per-message translation)
  2. _build_body            (Job A: full request body)
  3. _parse_retry_after     (Job B helper)
  4. _error_from_response   (Job B: HTTP status -> ProviderError subclass)
  5. _StreamNormalizer      (Job C: pure chunk -> StreamEvent state machine)
  6. OpenAICompatibleProvider end-to-end via httpx.MockTransport
  7. Lifecycle, protocol conformance, OpenRouter factory
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import TypedDict, Unpack

import httpx
import pytest

from rath_cli.provider.base import (
    AuthenticationError,
    ContextLengthError,
    InvalidRequestError,
    ModelProvider,
    ProviderConnectionError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
)
from rath_cli.provider.openai import (
    OpenAICompatibleProvider,
    _build_body,
    _error_from_response,
    _parse_retry_after,
    _StreamNormalizer,
    message_to_openai,
    openrouter_provider,
)
from rath_cli.provider.zen import (
    default_opencode_version,
    opencode_free_headers,
    opencode_zen_provider,
)
from rath_cli.types import (
    Message,
    MessageEndEvent,
    MessageStartEvent,
    ModelRequest,
    ProviderErrorEvent,
    StreamEvent,
    TextBlock,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultBlock,
    UsageEvent,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

Handler = Callable[[httpx.Request], httpx.Response]

REQ = ModelRequest(model="gpt-test", messages=[Message.user("hi")])


def sse(*payloads: dict[str, object] | str) -> str:
    """Build an SSE body: dicts become JSON ``data:`` lines, strings are raw."""
    return "".join(
        f"data: {p if isinstance(p, str) else json.dumps(p)}\n\n" for p in payloads
    )


def chunk(
    *,
    content: str | None = None,
    tool_calls: list[dict[str, object]] | None = None,
    finish_reason: str | None = None,
    id: str = "chatcmpl-1",
    model: str = "gpt-test",
) -> dict[str, object]:
    """Build one OpenAI streaming chunk."""
    delta: dict[str, object] = {}
    if content is not None:
        delta["content"] = content
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    return {
        "id": id,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


def usage_chunk(prompt: int = 10, completion: int = 5) -> dict[str, object]:
    return {
        "id": "chatcmpl-1",
        "model": "gpt-test",
        "choices": [],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }


def ok(body: str) -> Handler:
    """Handler that always answers 200 with the given SSE body."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text=body, headers={"content-type": "text/event-stream"}
        )

    return handler


class ProviderOptions(TypedDict, total=False):
    base_url: str
    extra_headers: dict[str, str]
    include_usage: bool
    provider_name: str


def make_provider(
    handler: Handler, **kwargs: Unpack[ProviderOptions]
) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        "sk-test", transport=httpx.MockTransport(handler), **kwargs
    )


async def collect(
    provider: OpenAICompatibleProvider, request: ModelRequest = REQ
) -> list[StreamEvent]:
    async with aclosing(provider.stream(request)) as events:
        return [e async for e in events]


def types_of(events: list[StreamEvent]) -> list[type]:
    return [type(e) for e in events]


class ChunkedByteStream(httpx.AsyncByteStream):
    """Byte stream that yields given chunks, optionally raising afterwards,
    and records whether HTTPX closed it."""

    def __init__(
        self, chunks: list[bytes], *, raise_after: Exception | None = None
    ) -> None:
        self._chunks = chunks
        self._raise_after = raise_after
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for c in self._chunks:
            yield c
        if self._raise_after is not None:
            raise self._raise_after

    async def aclose(self) -> None:
        self.closed = True



def test_user_message_translates_to_plain_text() -> None:
    assert message_to_openai(Message.user("hello")) == [
        {"role": "user", "content": "hello"}
    ]


def test_system_message_translates_to_plain_text() -> None:
    assert message_to_openai(Message.system("be brief")) == [
        {"role": "system", "content": "be brief"}
    ]


def test_user_message_joins_multiple_text_blocks() -> None:
    msg = Message.user(content=[TextBlock(text="a"), TextBlock(text="b")])
    assert message_to_openai(msg) == [{"role": "user", "content": "ab"}]


def test_user_message_with_non_text_block_is_rejected() -> None:
    msg = Message.user(
        content=[ToolCallBlock(id="c1", name="f", arguments={})]
    )
    with pytest.raises(InvalidRequestError):
        message_to_openai(msg)


def test_assistant_text_only() -> None:
    assert message_to_openai(Message.assistant("sure")) == [
        {"role": "assistant", "content": "sure"}
    ]


def test_assistant_tool_call_only_has_null_content_and_string_arguments() -> None:
    msg = Message.assistant(
        content=[ToolCallBlock(id="call_1", name="read_file", arguments={"path": "a.py"})]
    )
    [out] = message_to_openai(msg)

    assert out["role"] == "assistant"
    assert out["content"] is None
    assert out["tool_calls"] == [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "read_file", "arguments": '{"path": "a.py"}'},
        }
    ]
    # Arguments must be a JSON *string*, not an object.
    calls = out["tool_calls"]
    assert isinstance(calls, list)
    args = calls[0]["function"]["arguments"]
    assert isinstance(args, str)
    assert json.loads(args) == {"path": "a.py"}


def test_assistant_text_and_multiple_tool_calls_preserve_order() -> None:
    msg = Message.assistant(
        content=[
            TextBlock(text="Let me look."),
            ToolCallBlock(id="a", name="f", arguments={"x": 1}),
            ToolCallBlock(id="b", name="g", arguments={}),
        ]
    )
    [out] = message_to_openai(msg)

    assert out["content"] == "Let me look."
    calls = out["tool_calls"]
    assert isinstance(calls, list)
    assert [c["id"] for c in calls] == ["a", "b"]
    assert calls[1]["function"]["arguments"] == "{}"


def test_tool_result_translates_to_tool_message() -> None:
    assert message_to_openai(Message.tool_result("call_1", "file contents")) == [
        {"role": "tool", "tool_call_id": "call_1", "content": "file contents"}
    ]


def test_tool_result_error_is_prefixed() -> None:
    [out] = message_to_openai(Message.tool_result("c1", "not found", is_error=True))
    assert out["content"] == "Error: not found"


def test_tool_message_with_multiple_results_expands_to_multiple_messages() -> None:
    msg = Message(
        role="tool",
        content=[
            ToolResultBlock(tool_call_id="a", content="A"),
            ToolResultBlock(tool_call_id="b", content="B"),
        ],
    )
    assert message_to_openai(msg) == [
        {"role": "tool", "tool_call_id": "a", "content": "A"},
        {"role": "tool", "tool_call_id": "b", "content": "B"},
    ]


def test_body_minimal_request() -> None:
    body = _build_body(REQ)
    assert body == {
        "model": "gpt-test",
        "messages": [{"role": "user", "content": "hi"}],
        "stream": True,
        "stream_options": {"include_usage": True},
    }


def test_body_prepends_system_prompt() -> None:
    req = ModelRequest(model="m", system="sys", messages=[Message.user("q")])
    messages = _build_body(req)["messages"]
    assert isinstance(messages, list)
    assert messages[0] == {"role": "system", "content": "sys"}
    assert messages[1] == {"role": "user", "content": "q"}


def test_body_includes_optional_params_only_when_set() -> None:
    body = _build_body(REQ)
    assert "temperature" not in body
    assert "max_tokens" not in body

    req = ModelRequest(
        model="m", messages=[Message.user("q")], temperature=0.0, max_tokens=64
    )
    body = _build_body(req)
    assert body["temperature"] == 0.0  # 0.0 is falsy but must still be sent
    assert body["max_tokens"] == 64


def test_body_without_usage_option() -> None:
    assert "stream_options" not in _build_body(REQ, include_usage=False)


def test_body_flattens_multi_result_tool_messages() -> None:
    req = ModelRequest(
        model="m",
        messages=[
            Message.user("q"),
            Message.assistant(
                content=[
                    ToolCallBlock(id="a", name="f", arguments={}),
                    ToolCallBlock(id="b", name="f", arguments={}),
                ]
            ),
            Message(
                role="tool",
                content=[
                    ToolResultBlock(tool_call_id="a", content="A"),
                    ToolResultBlock(tool_call_id="b", content="B"),
                ],
            ),
        ],
    )
    messages = _build_body(req)["messages"]
    assert isinstance(messages, list)
    roles = [m["role"] for m in messages]
    assert roles == ["user", "assistant", "tool", "tool"]



@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("2", 2.0),
        ("1.5", 1.5),
        ("0", 0.0),
        ("-3", 0.0),  # clamped
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),  # HTTP-date not supported
        ("soon", None),
    ],
)
def test_parse_retry_after(value: str | None, expected: float | None) -> None:
    assert _parse_retry_after(value) == expected


# ===========================================================================
# 4. _error_from_response
# ===========================================================================


def _err(
    status: int, body: object = None, headers: dict[str, str] | None = None
) -> ProviderError:
    text = body if isinstance(body, str) else json.dumps(body or {})
    return _error_from_response(status, httpx.Headers(headers or {}), text, "openai")


@pytest.mark.parametrize(
    ("status", "exc_type", "retryable"),
    [
        (401, AuthenticationError, False),
        (403, AuthenticationError, False),
        (429, RateLimitError, True),
        (400, InvalidRequestError, False),
        (413, InvalidRequestError, False),
        (422, InvalidRequestError, False),
        (500, ProviderUnavailableError, True),
        (502, ProviderUnavailableError, True),
        (503, ProviderUnavailableError, True),
        (404, ProviderError, False),
    ],
)
def test_error_status_mapping(status: int, exc_type: type, retryable: bool) -> None:
    exc = _err(status, {"error": {"message": "boom"}})
    assert type(exc) is exc_type
    assert exc.status_code == status
    assert exc.provider == "openai"
    assert exc.retryable is retryable
    assert exc.message == "boom"


@pytest.mark.parametrize(
    "error",
    [
        {"message": "too long", "code": "context_length_exceeded"},
        {"message": "This model's maximum context length is 8192 tokens"},
        {"message": "Too many tokens in request"},
    ],
)
def test_400_context_length_detection(error: dict[str, str]) -> None:
    exc = _err(400, {"error": error})
    assert isinstance(exc, ContextLengthError)
    assert isinstance(exc, InvalidRequestError)  # subclass relationship holds


def test_429_parses_retry_after_header() -> None:
    exc = _err(429, {"error": {"message": "slow down"}}, {"Retry-After": "7"})
    assert isinstance(exc, RateLimitError)
    assert exc.retry_after == 7.0


def test_429_without_retry_after_header() -> None:
    exc = _err(429, {})
    assert isinstance(exc, RateLimitError)
    assert exc.retry_after is None


def test_error_body_with_string_error() -> None:
    assert _err(400, {"error": "plain string error"}).message == "plain string error"


def test_error_body_not_json_falls_back_to_raw_text() -> None:
    exc = _err(502, "<html>Bad Gateway</html>")
    assert isinstance(exc, ProviderUnavailableError)
    assert "Bad Gateway" in exc.message


def test_error_body_raw_text_is_truncated() -> None:
    exc = _err(500, "x" * 5000)
    assert len(exc.message) <= 500


def test_error_body_json_list_does_not_crash() -> None:
    exc = _err(500, "[1, 2, 3]")
    assert isinstance(exc, ProviderUnavailableError)



def feed_all(n: _StreamNormalizer, *payloads: dict[str, object]) -> list[StreamEvent]:
    out: list[StreamEvent] = []
    for p in payloads:
        out += n.feed(p)
    return out


def test_normalizer_text_stream() -> None:
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(content=""),  # role-only first chunk with empty content
        chunk(content="Hel"),
        chunk(content="lo"),
        chunk(finish_reason="stop"),
    )
    events += n.finish()

    assert types_of(events) == [
        MessageStartEvent,
        TextDeltaEvent,
        TextDeltaEvent,
        MessageEndEvent,
    ]
    assert events[0] == MessageStartEvent(message_id="chatcmpl-1", model="gpt-test")
    assert "".join(e.text for e in events if isinstance(e, TextDeltaEvent)) == "Hello"
    assert isinstance(events[-1], MessageEndEvent)
    assert events[-1].finish_reason == "stop"


def test_normalizer_message_start_emitted_once() -> None:
    n = _StreamNormalizer()
    events = feed_all(n, chunk(content="a"), chunk(content="b"), chunk(content="c"))
    assert types_of(events).count(MessageStartEvent) == 1


def test_normalizer_skips_none_and_empty_content() -> None:
    n = _StreamNormalizer()
    n.feed(chunk(content="x"))  # consume MessageStart
    assert n.feed(chunk(content="")) == []
    assert n.feed({"choices": [{"delta": {"content": None}, "finish_reason": None}]}) == []
    assert n.feed({"choices": [{"delta": {}, "finish_reason": None}]}) == []


def test_normalizer_missing_delta_is_tolerated() -> None:
    n = _StreamNormalizer()
    n.feed(chunk(content="x"))
    assert n.feed({"choices": [{"finish_reason": None}]}) == []


def test_normalizer_single_tool_call_fragments() -> None:
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(tool_calls=[{"index": 0, "id": "call_A", "type": "function",
                           "function": {"name": "read_file", "arguments": ""}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": '{"path":'}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": ' "a.py"}'}}]),
        chunk(finish_reason="tool_calls"),
    )
    events += n.finish()

    assert types_of(events) == [
        MessageStartEvent,
        ToolCallStartEvent,
        ToolCallDeltaEvent,
        ToolCallDeltaEvent,
        ToolCallEndEvent,
        MessageEndEvent,
    ]
    assert events[1] == ToolCallStartEvent(id="call_A", name="read_file")
    deltas = [e for e in events if isinstance(e, ToolCallDeltaEvent)]
    assert all(d.id == "call_A" for d in deltas)  # index mapped back to id
    assert json.loads("".join(d.arguments_delta for d in deltas)) == {"path": "a.py"}
    assert events[4] == ToolCallEndEvent(id="call_A")
    assert isinstance(events[-1], MessageEndEvent)
    assert events[-1].finish_reason == "tool_use"


def test_normalizer_parallel_tool_calls() -> None:
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(tool_calls=[{"index": 0, "id": "A", "function": {"name": "f", "arguments": ""}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": '{"x":1}'}}]),
        chunk(tool_calls=[{"index": 1, "id": "B", "function": {"name": "g", "arguments": ""}}]),
        chunk(tool_calls=[{"index": 1, "function": {"arguments": '{"y":2}'}}]),
        chunk(finish_reason="tool_calls"),
    )

    starts = [e for e in events if isinstance(e, ToolCallStartEvent)]
    deltas = [e for e in events if isinstance(e, ToolCallDeltaEvent)]
    ends = [e for e in events if isinstance(e, ToolCallEndEvent)]
    assert [(s.id, s.name) for s in starts] == [("A", "f"), ("B", "g")]
    assert [(d.id, d.arguments_delta) for d in deltas] == [("A", '{"x":1}'), ("B", '{"y":2}')]
    assert {e.id for e in ends} == {"A", "B"}
    # Every End comes after every Start/Delta.
    last_non_end = max(i for i, e in enumerate(events) if not isinstance(e, ToolCallEndEvent))
    first_end = min(i for i, e in enumerate(events) if isinstance(e, ToolCallEndEvent))
    assert first_end > last_non_end


def test_normalizer_tool_call_complete_in_one_chunk() -> None:
    """Some compatible servers send id + name + full arguments at once."""
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(tool_calls=[{"index": 0, "id": "X", "function": {"name": "f", "arguments": '{"a":1}'}}]),
    )
    assert types_of(events) == [MessageStartEvent, ToolCallStartEvent, ToolCallDeltaEvent]
    assert events[2] == ToolCallDeltaEvent(id="X", arguments_delta='{"a":1}')


def test_normalizer_repeated_id_does_not_restart_tool_call() -> None:
    """Some servers repeat the id on every fragment; that must not emit a second Start."""
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(tool_calls=[{"index": 0, "id": "X", "function": {"name": "f", "arguments": "{"}}]),
        chunk(tool_calls=[{"index": 0, "id": "X", "function": {"arguments": "}"}}]),
    )
    assert types_of(events).count(ToolCallStartEvent) == 1
    assert types_of(events).count(ToolCallDeltaEvent) == 2


def test_normalizer_missing_index_and_id_get_defaults() -> None:
    n = _StreamNormalizer()
    events = feed_all(n, chunk(tool_calls=[{"function": {"name": "f", "arguments": ""}}]))
    assert events[1] == ToolCallStartEvent(id="call_0", name="f")


def test_normalizer_text_then_tool_call() -> None:
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(content="Checking."),
        chunk(tool_calls=[{"index": 0, "id": "A", "function": {"name": "f", "arguments": "{}"}}]),
        chunk(finish_reason="tool_calls"),
    )
    assert types_of(events) == [
        MessageStartEvent,
        TextDeltaEvent,
        ToolCallStartEvent,
        ToolCallDeltaEvent,
        ToolCallEndEvent,
    ]


def test_normalizer_usage_after_finish_is_kept() -> None:
    """OpenAI sends the usage chunk AFTER the finish_reason chunk."""
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(content="hi"),
        chunk(finish_reason="stop"),
        usage_chunk(prompt=12, completion=2),
    )
    events += n.finish()

    assert types_of(events) == [
        MessageStartEvent,
        TextDeltaEvent,
        UsageEvent,
        MessageEndEvent,
    ]
    end = events[-1]
    assert isinstance(end, MessageEndEvent)
    assert end.usage is not None
    assert end.usage.input_tokens == 12
    assert end.usage.output_tokens == 2
    assert end.usage.total_tokens == 14


def test_normalizer_usage_only_first_chunk_still_starts_message() -> None:
    n = _StreamNormalizer()
    events = n.feed(usage_chunk())
    assert types_of(events) == [MessageStartEvent, UsageEvent]


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("stop", "stop"),
        ("length", "length"),
        ("tool_calls", "tool_use"),
        ("function_call", "tool_use"),
        ("content_filter", "content_filter"),
        ("something_new", "something_new"),  # unknown reasons pass through
    ],
)
def test_normalizer_finish_reason_mapping(raw: str, normalized: str) -> None:
    n = _StreamNormalizer()
    n.feed(chunk(finish_reason=raw))
    [end] = n.finish()
    assert isinstance(end, MessageEndEvent)
    assert end.finish_reason == normalized


def test_normalizer_first_finish_reason_wins() -> None:
    n = _StreamNormalizer()
    n.feed(chunk(finish_reason="stop"))
    n.feed(chunk(finish_reason="length"))
    [end] = n.finish()
    assert isinstance(end, MessageEndEvent)
    assert end.finish_reason == "stop"


def test_normalizer_tool_calls_closed_only_once() -> None:
    n = _StreamNormalizer()
    events = feed_all(
        n,
        chunk(tool_calls=[{"index": 0, "id": "A", "function": {"name": "f", "arguments": "{}"}}]),
        chunk(finish_reason="tool_calls"),
        chunk(finish_reason="tool_calls"),
    )
    assert types_of(events).count(ToolCallEndEvent) == 1


def test_normalizer_midstream_error_dict() -> None:
    n = _StreamNormalizer()
    n.feed(chunk(content="a"))
    events = n.feed({"error": {"message": "overloaded", "code": "server_error"}})
    assert events == [ProviderErrorEvent(message="overloaded", code="server_error")]
    assert n.done is True


def test_normalizer_midstream_error_numeric_code_is_stringified() -> None:
    n = _StreamNormalizer()
    [ev] = n.feed({"error": {"message": "bad", "code": 500}})
    assert ev == ProviderErrorEvent(message="bad", code="500")


def test_normalizer_midstream_error_string() -> None:
    n = _StreamNormalizer()
    [ev] = n.feed({"error": "kaput"})
    assert ev == ProviderErrorEvent(message="kaput", code=None)


def test_normalizer_error_as_first_chunk_emits_no_message_start() -> None:
    n = _StreamNormalizer()
    events = n.feed({"error": {"message": "nope"}})
    assert types_of(events) == [ProviderErrorEvent]
    assert n.finish() == []


def test_normalizer_finish_without_finish_reason_raises() -> None:
    n = _StreamNormalizer()
    n.feed(chunk(content="partial"))
    with pytest.raises(ProviderError, match="unexpectedly") as info:
        n.finish()
    assert info.value.retryable is True


def test_normalizer_finish_on_empty_stream_raises() -> None:
    with pytest.raises(ProviderError):
        _StreamNormalizer().finish()


def test_normalizer_message_end_usage_none_when_never_reported() -> None:
    n = _StreamNormalizer()
    n.feed(chunk(finish_reason="stop"))
    [end] = n.finish()
    assert isinstance(end, MessageEndEvent)
    assert end.usage is None


# ===========================================================================
# 6. OpenAICompatibleProvider: end-to-end over MockTransport
# ===========================================================================

# --- 6a. Outgoing request ---------------------------------------------------


async def test_request_url_method_headers_and_body() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["req"] = request
        return httpx.Response(200, text=sse(chunk(finish_reason="stop"), "[DONE]"))

    req = ModelRequest(
        model="gpt-test",
        system="sys",
        temperature=0.3,
        messages=[
            Message.user("q"),
            Message.assistant(content=[ToolCallBlock(id="c1", name="f", arguments={"x": 1})]),
            Message.tool_result("c1", "ok"),
        ],
    )
    await collect(make_provider(handler), req)

    sent = captured["req"]
    assert sent.method == "POST"
    assert str(sent.url) == "https://api.openai.com/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer sk-test"

    body = json.loads(sent.content)
    assert body["model"] == "gpt-test"
    assert body["stream"] is True
    assert body["temperature"] == 0.3
    assert "max_tokens" not in body
    assert body["stream_options"] == {"include_usage": True}
    msgs = body["messages"]
    assert msgs[0] == {"role": "system", "content": "sys"}
    assert msgs[1] == {"role": "user", "content": "q"}
    assert msgs[2]["content"] is None
    assert msgs[2]["tool_calls"][0]["function"]["arguments"] == '{"x": 1}'
    assert msgs[3] == {"role": "tool", "tool_call_id": "c1", "content": "ok"}


async def test_custom_base_url_and_extra_headers() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["req"] = request
        return httpx.Response(200, text=sse(chunk(finish_reason="stop"), "[DONE]"))

    provider = make_provider(
        handler, base_url="http://localhost:11434/v1", extra_headers={"X-Custom": "1"}
    )
    await collect(provider)

    assert str(captured["req"].url) == "http://localhost:11434/v1/chat/completions"
    assert captured["req"].headers["x-custom"] == "1"


async def test_include_usage_false_omits_stream_options() -> None:
    captured: dict[str, dict[str, object]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, text=sse(chunk(finish_reason="stop"), "[DONE]"))

    await collect(make_provider(handler, include_usage=False))
    assert "stream_options" not in captured["body"]


async def test_stream_is_lazy_no_request_until_iterated() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text=sse(chunk(finish_reason="stop"), "[DONE]"))

    provider = make_provider(handler)
    gen = provider.stream(REQ)  # async generator: nothing runs yet
    assert calls == 0
    async with aclosing(gen) as events:
        async for _ in events:
            pass
    assert calls == 1


async def test_invalid_message_raises_before_any_http_call() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text="")

    bad = ModelRequest(
        model="m",
        messages=[Message.user(content=[ToolCallBlock(id="c", name="f", arguments={})])],
    )
    with pytest.raises(InvalidRequestError):
        await collect(make_provider(handler), bad)
    assert calls == 0



async def test_text_stream_end_to_end() -> None:
    body = sse(
        chunk(content=""),
        chunk(content="Hel"),
        chunk(content="lo"),
        chunk(finish_reason="stop"),
        usage_chunk(12, 2),
        "[DONE]",
    )
    events = await collect(make_provider(ok(body)))

    assert types_of(events) == [
        MessageStartEvent,
        TextDeltaEvent,
        TextDeltaEvent,
        UsageEvent,
        MessageEndEvent,
    ]
    end = events[-1]
    assert isinstance(end, MessageEndEvent)
    assert end.finish_reason == "stop"
    assert end.usage is not None and end.usage.input_tokens == 12


async def test_tool_call_stream_end_to_end() -> None:
    body = sse(
        chunk(tool_calls=[{"index": 0, "id": "call_A", "type": "function",
                           "function": {"name": "read_file", "arguments": ""}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": '{"path":'}}]),
        chunk(tool_calls=[{"index": 0, "function": {"arguments": ' "a.py"}'}}]),
        chunk(tool_calls=[{"index": 1, "id": "call_B", "type": "function",
                           "function": {"name": "read_file", "arguments": '{"path": "b.py"}'}}]),
        chunk(finish_reason="tool_calls"),
        usage_chunk(),
        "[DONE]",
    )
    events = await collect(make_provider(ok(body)))

    assert types_of(events) == [
        MessageStartEvent,
        ToolCallStartEvent,
        ToolCallDeltaEvent,
        ToolCallDeltaEvent,
        ToolCallStartEvent,
        ToolCallDeltaEvent,
        ToolCallEndEvent,
        ToolCallEndEvent,
        UsageEvent,
        MessageEndEvent,
    ]
    args: dict[str, str] = {}
    for e in events:
        if isinstance(e, ToolCallDeltaEvent):
            args[e.id] = args.get(e.id, "") + e.arguments_delta
    assert json.loads(args["call_A"]) == {"path": "a.py"}
    assert json.loads(args["call_B"]) == {"path": "b.py"}
    assert isinstance(events[-1], MessageEndEvent)
    assert events[-1].finish_reason == "tool_use"


async def test_clean_eof_after_finish_reason_without_done_is_ok() -> None:
    body = sse(chunk(content="hi"), chunk(finish_reason="stop"))  # no [DONE]
    events = await collect(make_provider(ok(body)))
    assert isinstance(events[-1], MessageEndEvent)


async def test_events_after_done_are_ignored() -> None:
    body = sse(chunk(content="a"), chunk(finish_reason="stop"), "[DONE]", chunk(content="ZZZ"))
    events = await collect(make_provider(ok(body)))
    texts = [e.text for e in events if isinstance(e, TextDeltaEvent)]
    assert texts == ["a"]


async def test_sse_comments_and_keepalives_are_ignored() -> None:
    body = ": OPENROUTER PROCESSING\n\n" + sse(chunk(content="x")) + ": ping\n\n" + sse(
        chunk(finish_reason="stop"), "[DONE]"
    )
    events = await collect(make_provider(ok(body)))
    assert types_of(events) == [MessageStartEvent, TextDeltaEvent, MessageEndEvent]


async def test_sse_split_across_arbitrary_byte_chunks() -> None:
    raw = sse(chunk(content="Hello"), chunk(content=" world"), chunk(finish_reason="stop"), "[DONE]")
    data = raw.encode()
    pieces = [data[i : i + 7] for i in range(0, len(data), 7)]  # awkward 7-byte splits

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=ChunkedByteStream(pieces))

    events = await collect(make_provider(handler))
    text = "".join(e.text for e in events if isinstance(e, TextDeltaEvent))
    assert text == "Hello world"
    assert isinstance(events[-1], MessageEndEvent)


async def test_crlf_line_endings() -> None:
    body = sse(chunk(content="x"), chunk(finish_reason="stop"), "[DONE]").replace("\n", "\r\n")
    events = await collect(make_provider(ok(body)))
    assert types_of(events) == [MessageStartEvent, TextDeltaEvent, MessageEndEvent]



@pytest.mark.parametrize(
    ("status", "body", "exc_type"),
    [
        (401, {"error": {"message": "bad key"}}, AuthenticationError),
        (403, {"error": {"message": "forbidden"}}, AuthenticationError),
        (400, {"error": {"message": "x", "code": "context_length_exceeded"}}, ContextLengthError),
        (400, {"error": {"message": "bad temperature"}}, InvalidRequestError),
        (500, {"error": {"message": "internal"}}, ProviderUnavailableError),
        (503, {"error": {"message": "overloaded"}}, ProviderUnavailableError),
        (418, {"error": {"message": "teapot"}}, ProviderError),
    ],
)
async def test_http_errors_are_normalized(
    status: int, body: dict[str, object], exc_type: type[ProviderError]
) -> None:
    provider = make_provider(lambda r: httpx.Response(status, json=body))
    with pytest.raises(exc_type) as info:
        await collect(provider)
    assert type(info.value) is exc_type
    assert info.value.provider == "openai"
    assert info.value.status_code == status


async def test_http_error_message_comes_from_body() -> None:
    provider = make_provider(
        lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key"}})
    )
    with pytest.raises(AuthenticationError, match="Incorrect API key"):
        await collect(provider)


async def test_rate_limit_retry_after_end_to_end() -> None:
    provider = make_provider(
        lambda r: httpx.Response(429, headers={"Retry-After": "2"}, json={"error": {"message": "slow"}})
    )
    with pytest.raises(RateLimitError) as info:
        await collect(provider)
    assert info.value.retry_after == 2.0
    assert info.value.retryable is True


async def test_http_error_with_html_body() -> None:
    provider = make_provider(lambda r: httpx.Response(502, text="<html>Bad Gateway</html>"))
    with pytest.raises(ProviderUnavailableError, match="Bad Gateway"):
        await collect(provider)


async def test_http_error_yields_no_events() -> None:
    provider = make_provider(lambda r: httpx.Response(500, json={}))
    seen: list[StreamEvent] = []
    with pytest.raises(ProviderUnavailableError):
        async with aclosing(provider.stream(REQ)) as events:
            async for e in events:
                seen.append(e)
    assert seen == []


async def test_httpx_status_error_never_leaks() -> None:
    provider = make_provider(lambda r: httpx.Response(500, json={}))
    with pytest.raises(ProviderError) as info:
        await collect(provider)
    assert not isinstance(info.value, httpx.HTTPError)


# --- 6d. Network failures -----------------------------------------------------


async def test_connect_error_is_normalized() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(ProviderConnectionError, match="Connection failed") as info:
        await collect(make_provider(handler))
    assert info.value.provider == "openai"
    assert info.value.retryable is True
    assert isinstance(info.value.__cause__, httpx.ConnectError)


async def test_timeout_is_normalized() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    with pytest.raises(ProviderConnectionError, match="Timed out") as info:
        await collect(make_provider(handler))
    assert isinstance(info.value.__cause__, httpx.TimeoutException)


async def test_connection_drop_mid_stream_is_normalized() -> None:
    first = sse(chunk(content="partial")).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        stream = ChunkedByteStream(
            [first], raise_after=httpx.ReadError("connection reset", request=request)
        )
        return httpx.Response(200, stream=stream)

    seen: list[StreamEvent] = []
    with pytest.raises(ProviderConnectionError):
        async with aclosing(make_provider(handler).stream(REQ)) as events:
            async for e in events:
                seen.append(e)
    # Events before the drop were still delivered.
    assert types_of(seen) == [MessageStartEvent, TextDeltaEvent]


# --- 6e. Malformed / incomplete streams --------------------------------------


async def test_malformed_json_raises_provider_error() -> None:
    body = sse(chunk(content="a")) + "data: {not json\n\n"
    with pytest.raises(ProviderError, match="Malformed") as info:
        await collect(make_provider(ok(body)))
    assert info.value.provider == "openai"
    assert isinstance(info.value.__cause__, json.JSONDecodeError)


async def test_non_object_json_raises_provider_error() -> None:
    body = sse(chunk(content="a")) + "data: [1, 2, 3]\n\n"
    with pytest.raises(ProviderError, match="expected object"):
        await collect(make_provider(ok(body)))


async def test_truncated_stream_raises_with_provider_name() -> None:
    body = sse(chunk(content="Hel"))  # no finish_reason, no [DONE]
    with pytest.raises(ProviderError, match="unexpectedly") as info:
        await collect(make_provider(ok(body)))
    assert info.value.provider == "openai"  # filled in by stream()
    assert info.value.retryable is True


async def test_done_without_finish_reason_raises() -> None:
    body = sse(chunk(content="Hel"), "[DONE]")
    with pytest.raises(ProviderError, match="unexpectedly"):
        await collect(make_provider(ok(body)))


async def test_empty_200_body_raises() -> None:
    with pytest.raises(ProviderError, match="unexpectedly"):
        await collect(make_provider(ok("")))


# --- 6f. Mid-stream error events ----------------------------------------------


async def test_midstream_error_event_ends_stream_without_message_end() -> None:
    body = sse(
        chunk(content="a"),
        {"error": {"message": "overloaded", "code": "server_error"}},
        chunk(content="never seen"),
        chunk(finish_reason="stop"),
    )
    events = await collect(make_provider(ok(body)))

    assert types_of(events) == [MessageStartEvent, TextDeltaEvent, ProviderErrorEvent]
    assert events[-1] == ProviderErrorEvent(message="overloaded", code="server_error")


async def test_midstream_error_as_first_event() -> None:
    body = sse({"error": {"message": "nope"}})
    events = await collect(make_provider(ok(body)))
    assert events == [ProviderErrorEvent(message="nope", code=None)]


# --- 6g. Cancellation / early exit --------------------------------------------


async def test_early_break_closes_http_stream() -> None:
    raw = sse(chunk(content="a"), chunk(content="b"), chunk(content="c"),
              chunk(finish_reason="stop"), "[DONE]").encode()
    byte_stream = ChunkedByteStream([raw[:60], raw[60:]])

    provider = make_provider(lambda r: httpx.Response(200, stream=byte_stream))
    async with aclosing(provider.stream(REQ)) as events:
        async for e in events:
            if isinstance(e, TextDeltaEvent):
                break

    assert byte_stream.closed is True


async def test_http_stream_closed_after_normal_completion() -> None:
    raw = sse(chunk(content="a"), chunk(finish_reason="stop"), "[DONE]").encode()
    byte_stream = ChunkedByteStream([raw])
    await collect(make_provider(lambda r: httpx.Response(200, stream=byte_stream)))
    assert byte_stream.closed is True


async def test_http_stream_closed_after_error_status() -> None:
    byte_stream = ChunkedByteStream([b'{"error": {"message": "x"}}'])
    provider = make_provider(lambda r: httpx.Response(500, stream=byte_stream))
    with pytest.raises(ProviderUnavailableError):
        await collect(provider)
    assert byte_stream.closed is True


# ===========================================================================
# 7. Lifecycle, protocol conformance, OpenRouter factory
# ===========================================================================


def test_satisfies_model_provider_protocol() -> None:
    assert isinstance(OpenAICompatibleProvider("k"), ModelProvider)


def test_default_name_and_custom_name() -> None:
    assert OpenAICompatibleProvider("k").name == "openai"
    assert OpenAICompatibleProvider("k", provider_name="groq").name == "groq"


async def test_custom_provider_name_appears_in_errors() -> None:
    provider = make_provider(lambda r: httpx.Response(401, json={}), provider_name="groq")
    with pytest.raises(AuthenticationError) as info:
        await collect(provider)
    assert info.value.provider == "groq"


async def test_async_context_manager_returns_self_and_closes_client() -> None:
    provider = make_provider(ok(""))
    async with provider as p:
        assert p is provider
        assert provider._client.is_closed is False
    assert provider._client.is_closed is True


async def test_aclose_closes_client() -> None:
    provider = make_provider(ok(""))
    await provider.aclose()
    assert provider._client.is_closed is True


async def test_provider_reusable_across_multiple_streams() -> None:
    body = sse(chunk(content="x"), chunk(finish_reason="stop"), "[DONE]")
    async with make_provider(ok(body)) as provider:
        first = await collect(provider)
        second = await collect(provider)
    assert types_of(first) == types_of(second)


def test_openrouter_factory_defaults() -> None:
    p = openrouter_provider("k")
    assert isinstance(p, OpenAICompatibleProvider)
    assert p.name == "openrouter"
    assert str(p._client.base_url).rstrip("/") == "https://openrouter.ai/api/v1"
    assert "http-referer" not in p._client.headers
    assert "x-title" not in p._client.headers


async def test_openrouter_factory_sends_attribution_headers() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["req"] = request
        return httpx.Response(200, text=sse(chunk(finish_reason="stop"), "[DONE]"))

    provider = openrouter_provider(
        "or-key",
        app_name="Harness",
        app_url="https://github.com/UltraInstinct21/harness",
        transport=httpx.MockTransport(handler),
    )
    await collect(provider)

    sent = captured["req"]
    assert str(sent.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer or-key"
    assert sent.headers["x-title"] == "Harness"
    assert sent.headers["http-referer"] == "https://github.com/UltraInstinct21/harness"


async def test_openrouter_errors_carry_openrouter_name() -> None:
    provider = openrouter_provider(
        "k", transport=httpx.MockTransport(lambda r: httpx.Response(429, json={}))
    )
    with pytest.raises(RateLimitError) as info:
        await collect(provider)
    assert info.value.provider == "openrouter"


async def test_zen_chat_completions_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://opencode.ai/inference/openai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer zen-key"
        return httpx.Response(200, text=sse(chunk(finish_reason="stop"), "[DONE]"))

    provider = opencode_zen_provider("zen-key", transport=httpx.MockTransport(handler))
    assert provider.name == "opencode_zen"
    await collect(provider)


def test_zen_free_usage_limit_fails_immediately() -> None:
    exc = _error_from_response(
        429,
        httpx.Headers({"Retry-After": "4482"}),
        '{"error":{"type":"FreeUsageLimitError","message":"Free usage limit reached"}}',
        "opencode_zen",
    )
    assert isinstance(exc, RateLimitError)
    assert not exc.retryable
    assert exc.retry_after == 4482
    assert "Free usage limit reached" in exc.message


def test_zen_default_user_agent_version_is_current() -> None:
    # The gateway refuses stale versions (2.1.1) with FreeUsageLimitError.
    version = default_opencode_version()
    assert opencode_free_headers()["User-Agent"] == f"opencode/latest/{version}/cli"
    assert tuple(int(p) for p in version.split(".")) >= (2, 6, 7)


def test_llama_cpp_context_overflow_classified_as_context_length_error() -> None:
    exc = _error_from_response(
        400,
        httpx.Headers(),
        '{"error":{"type":"exceed_context_size_error","message":"request (68263 tokens) exceeds the available context size (65536 tokens), try increasing it"}}',
        "llama_cpp",
    )
    assert isinstance(exc, ContextLengthError)


def test_llama_cpp_parallel_slot_context_window_division() -> None:
    from rath_cli.provider.llama_cpp import _extract_context_window_from_models

    args_payload = {
        "data": [
            {
                "id": "unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL",
                "status": {
                    "args": ["--ctx-size", "131072", "-np", "2"],
                },
            }
        ]
    }
    assert _extract_context_window_from_models(args_payload) == 65_536

    preset_payload = {
        "data": [
            {
                "id": "unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL",
                "status": {
                    "preset": "ctx-size = 196608\nparallel = 3\n",
                },
            }
        ]
    }
    assert _extract_context_window_from_models(preset_payload) == 65_536
