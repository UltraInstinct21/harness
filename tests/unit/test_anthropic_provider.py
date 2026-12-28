import json
from collections.abc import AsyncIterator

import httpx
import pytest

from rath_cli.provider import (
    AnthropicProvider,
    AuthenticationError,
    ContextLengthError,
    InvalidRequestError,
    ModelProvider,
    ProviderConnectionError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
)
from rath_cli.types import (
    Message,
    MessageEndEvent,
    MessageStartEvent,
    ModelRequest,
    ProviderErrorEvent,
    TextBlock,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    Usage,
    UsageEvent,
)


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def _sse(event: str, payload: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n".encode()


def test_anthropic_satisfies_model_provider_protocol() -> None:
    provider = AnthropicProvider("sk-ant-test")
    assert isinstance(provider, ModelProvider)
    assert provider.name == "anthropic"


async def test_anthropic_request_headers_and_body_translation() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        stream = _ChunkStream(
            [
                _sse(
                    "message_start",
                    {
                        "type": "message_start",
                        "message": {
                            "id": "msg_1",
                            "model": "claude-sonnet-4-20250514",
                            "usage": {"input_tokens": 12, "output_tokens": 0},
                        },
                    },
                ),
                _sse(
                    "message_delta",
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": "end_turn"},
                        "usage": {"output_tokens": 4},
                    },
                ),
                _sse("message_stop", {"type": "message_stop"}),
            ]
        )
        return httpx.Response(200, stream=stream)

    req = ModelRequest(
        model="claude-sonnet-4-20250514",
        system="Top system.",
        temperature=0.3,
        max_tokens=512,
        messages=[
            Message.system("Extra system."),
            Message.user("Check files"),
            Message.assistant(
                [
                    TextBlock(text="Sure"),
                    ToolCallBlock(id="tu_1", name="read", arguments={"path": "a.py"}),
                ]
            ),
            Message.tool_result("tu_1", "print(1)"),
            Message.tool_result("tu_2", "boom", is_error=True),
        ],
    )

    transport = httpx.MockTransport(handler)
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        _ = [ev async for ev in provider.stream(req)]

    assert captured["path"] == "/v1/messages"
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["x-api-key"] == "sk-ant-key"
    assert headers["anthropic-version"] == "2023-06-01"

    body = captured["body"]
    assert body == {
        "model": "claude-sonnet-4-20250514",
        "system": "Top system.\n\nExtra system.",
        "temperature": 0.3,
        "max_tokens": 512,
        "stream": True,
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Check files"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Sure"},
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "read",
                        "input": {"path": "a.py"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_1",
                        "content": "print(1)",
                        "is_error": False,
                    },
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_2",
                        "content": "boom",
                        "is_error": True,
                    },
                ],
            },
        ],
    }


async def test_anthropic_streams_text_and_combines_usage() -> None:
    stream = _ChunkStream(
        [
            _sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg_123",
                        "model": "claude-sonnet-4-20250514",
                        "usage": {"input_tokens": 20, "output_tokens": 0},
                    },
                },
            ),
            _sse("ping", {"type": "ping"}),
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Hello"},
                },
            ),
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": " world"},
                },
            ),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 7},
                },
            ),
            _sse("message_stop", {"type": "message_stop"}),
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    req = ModelRequest(model="claude-sonnet-4-20250514", messages=[Message.user("Hi")])
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        events = [ev async for ev in provider.stream(req)]

    assert events == [
        MessageStartEvent(message_id="msg_123", model="claude-sonnet-4-20250514"),
        UsageEvent(usage=Usage(prompt_tokens=20, completion_tokens=0, total_tokens=20)),
        TextDeltaEvent(text="Hello"),
        TextDeltaEvent(text=" world"),
        UsageEvent(usage=Usage(prompt_tokens=20, completion_tokens=7, total_tokens=27)),
        MessageEndEvent(
            finish_reason="stop",
            usage=Usage(prompt_tokens=20, completion_tokens=7, total_tokens=27),
        ),
    ]
    assert stream.closed is True


async def test_anthropic_streams_tool_use_blocks() -> None:
    stream = _ChunkStream(
        [
            _sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": {"id": "msg_t", "model": "claude-sonnet-4-20250514"},
                },
            ),
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "add",
                        "input": {},
                    },
                },
            ),
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '{"a": 2'},
                },
            ),
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": ', "b": 3}'},
                },
            ),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse(
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
            ),
            _sse("message_stop", {"type": "message_stop"}),
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    req = ModelRequest(model="claude-sonnet-4-20250514", messages=[Message.user("2+3")])
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        events = [ev async for ev in provider.stream(req)]

    assert events == [
        MessageStartEvent(message_id="msg_t", model="claude-sonnet-4-20250514"),
        ToolCallStartEvent(id="toolu_1", name="add"),
        ToolCallDeltaEvent(id="toolu_1", arguments_delta='{"a": 2'),
        ToolCallDeltaEvent(id="toolu_1", arguments_delta=', "b": 3}'),
        ToolCallEndEvent(id="toolu_1"),
        MessageEndEvent(finish_reason="tool_use", usage=None),
    ]


async def test_anthropic_mid_stream_error_event() -> None:
    stream = _ChunkStream(
        [
            _sse(
                "error",
                {
                    "type": "error",
                    "error": {
                        "type": "overloaded_error",
                        "message": "Overloaded",
                    },
                },
            )
        ]
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    req = ModelRequest(model="claude-sonnet-4-20250514", messages=[Message.user("Hi")])
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        events = [ev async for ev in provider.stream(req)]

    assert events == [ProviderErrorEvent(message="Overloaded", code="overloaded_error")]


async def test_anthropic_unexpected_eof_raises_provider_error() -> None:
    stream = _ChunkStream(
        [
            _sse(
                "message_start",
                {"type": "message_start", "message": {"id": "m1", "model": "claude"}},
            )
        ]
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    req = ModelRequest(model="claude", messages=[Message.user("Hi")])
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        with pytest.raises(ProviderError) as exc_info:
            _ = [ev async for ev in provider.stream(req)]
    assert exc_info.value.retryable is True
    assert exc_info.value.provider == "anthropic"


@pytest.mark.parametrize(
    ("status", "body", "headers", "expected_cls", "expected_retry_after"),
    [
        (
            401,
            '{"error": {"type": "authentication_error", "message": "bad key"}}',
            {},
            AuthenticationError,
            None,
        ),
        (
            429,
            '{"error": {"type": "rate_limit_error", "message": "slow down"}}',
            {"retry-after": "12.5"},
            RateLimitError,
            12.5,
        ),
        (
            400,
            '{"error": {"type": "invalid_request_error", "message": "prompt is too long"}}',
            {},
            ContextLengthError,
            None,
        ),
        (
            400,
            '{"error": {"type": "invalid_request_error", "message": "bad param"}}',
            {},
            InvalidRequestError,
            None,
        ),
        (
            529,
            '{"error": {"type": "overloaded_error", "message": "overloaded"}}',
            {},
            ProviderUnavailableError,
            None,
        ),
    ],
)
async def test_anthropic_http_error_normalization(
    status: int,
    body: str,
    headers: dict[str, str],
    expected_cls: type[ProviderError],
    expected_retry_after: float | None,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(status, text=body, headers=headers)
    )
    req = ModelRequest(model="claude", messages=[Message.user("Hi")])
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        with pytest.raises(expected_cls) as exc_info:
            _ = [ev async for ev in provider.stream(req)]

    assert exc_info.value.provider == "anthropic"
    assert exc_info.value.status_code == status
    if expected_retry_after is not None:
        assert exc_info.value.retry_after == expected_retry_after


async def test_anthropic_network_error_normalization() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    transport = httpx.MockTransport(handler)
    req = ModelRequest(model="claude", messages=[Message.user("Hi")])
    async with AnthropicProvider("sk-ant-key", transport=transport) as provider:
        with pytest.raises(ProviderConnectionError) as exc_info:
            _ = [ev async for ev in provider.stream(req)]
    assert exc_info.value.provider == "anthropic"
    assert exc_info.value.retryable is True
