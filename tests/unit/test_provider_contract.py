"""Shared contract tests verifying every provider obeys the same ModelProvider interface."""

import json
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from rath_cli.provider import (
    AnthropicProvider,
    AuthenticationError,
    ModelProvider,
    OpenAICompatibleProvider,
    RateLimitError,
)
from rath_cli.types import (
    Message,
    MessageEndEvent,
    MessageStartEvent,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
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


def _openai_text_response() -> httpx.Response:
    return httpx.Response(
        200,
        stream=_ChunkStream(
            [
                b'data: {"id":"m1","model":"gpt-4o","choices":[{"delta":{"content":"Hello"}}]}\n\n',
                b'data: {"id":"m1","model":"gpt-4o","choices":[{"delta":{"content":" world"},"finish_reason":"stop"}]}\n\n',
                b"data: [DONE]\n\n",
            ]
        ),
    )


def _anthropic_text_response() -> httpx.Response:
    def sse(ev: str, payload: dict[str, object]) -> bytes:
        return f"event: {ev}\ndata: {json.dumps(payload)}\n\n".encode()

    return httpx.Response(
        200,
        stream=_ChunkStream(
            [
                sse(
                    "message_start",
                    {
                        "type": "message_start",
                        "message": {"id": "m1", "model": "claude-sonnet-4-20250514"},
                    },
                ),
                sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": "Hello"},
                    },
                ),
                sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": " world"},
                    },
                ),
                sse(
                    "message_delta",
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                ),
                sse("message_stop", {"type": "message_stop"}),
            ]
        ),
    )


def _openai_tool_response() -> httpx.Response:
    return httpx.Response(
        200,
        stream=_ChunkStream(
            [
                b'data: {"id":"m2","model":"gpt-4o","choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","type":"function","function":{"name":"add","arguments":"{\\"a\\": 1"}}]}}]}\n\n',
                b'data: {"id":"m2","model":"gpt-4o","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":", \\"b\\": 2}"}}]},"finish_reason":"tool_calls"}]}\n\n',
                b"data: [DONE]\n\n",
            ]
        ),
    )


def _anthropic_tool_response() -> httpx.Response:
    def sse(ev: str, payload: dict[str, object]) -> bytes:
        return f"event: {ev}\ndata: {json.dumps(payload)}\n\n".encode()

    return httpx.Response(
        200,
        stream=_ChunkStream(
            [
                sse(
                    "message_start",
                    {
                        "type": "message_start",
                        "message": {"id": "m2", "model": "claude-sonnet-4-20250514"},
                    },
                ),
                sse(
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {
                            "type": "tool_use",
                            "id": "c1",
                            "name": "add",
                            "input": {},
                        },
                    },
                ),
                sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {
                            "type": "input_json_delta",
                            "partial_json": '{"a": 1',
                        },
                    },
                ),
                sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {
                            "type": "input_json_delta",
                            "partial_json": ', "b": 2}',
                        },
                    },
                ),
                sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
                sse(
                    "message_delta",
                    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                ),
                sse("message_stop", {"type": "message_stop"}),
            ]
        ),
    )


ProviderFactoryFn = Callable[[httpx.MockTransport], ModelProvider]


@pytest.mark.parametrize(
    ("make_provider", "make_response"),
    [
        (
            lambda t: OpenAICompatibleProvider("k", transport=t),
            _openai_text_response,
        ),
        (
            lambda t: AnthropicProvider("k", transport=t),
            _anthropic_text_response,
        ),
    ],
    ids=["openai", "anthropic"],
)
async def test_contract_text_streaming(
    make_provider: ProviderFactoryFn,
    make_response: Callable[[], httpx.Response],
) -> None:
    transport = httpx.MockTransport(lambda _: make_response())
    req = ModelRequest(model="test-model", messages=[Message.user("Hi")])

    async with make_provider(transport) as provider:
        assert isinstance(provider, ModelProvider)
        events: list[StreamEvent] = [ev async for ev in provider.stream(req)]

    assert isinstance(events[0], MessageStartEvent)
    assert isinstance(events[-1], MessageEndEvent)
    assert events[-1].finish_reason == "stop"

    text = "".join(ev.text for ev in events if isinstance(ev, TextDeltaEvent))
    assert text == "Hello world"


@pytest.mark.parametrize(
    ("make_provider", "make_response"),
    [
        (
            lambda t: OpenAICompatibleProvider("k", transport=t),
            _openai_tool_response,
        ),
        (
            lambda t: AnthropicProvider("k", transport=t),
            _anthropic_tool_response,
        ),
    ],
    ids=["openai", "anthropic"],
)
async def test_contract_tool_call_streaming(
    make_provider: ProviderFactoryFn,
    make_response: Callable[[], httpx.Response],
) -> None:
    transport = httpx.MockTransport(lambda _: make_response())
    req = ModelRequest(model="test-model", messages=[Message.user("1+2")])

    async with make_provider(transport) as provider:
        events: list[StreamEvent] = [ev async for ev in provider.stream(req)]

    starts = [ev for ev in events if isinstance(ev, ToolCallStartEvent)]
    deltas = [ev for ev in events if isinstance(ev, ToolCallDeltaEvent)]
    ends = [ev for ev in events if isinstance(ev, ToolCallEndEvent)]

    assert starts == [ToolCallStartEvent(id="c1", name="add")]
    assert json.loads("".join(d.arguments_delta for d in deltas)) == {"a": 1, "b": 2}
    assert ends == [ToolCallEndEvent(id="c1")]
    assert isinstance(events[-1], MessageEndEvent)
    assert events[-1].finish_reason == "tool_use"


@pytest.mark.parametrize(
    "make_provider",
    [
        lambda t: OpenAICompatibleProvider("k", transport=t),
        lambda t: AnthropicProvider("k", transport=t),
    ],
    ids=["openai", "anthropic"],
)
async def test_contract_error_normalization(make_provider: ProviderFactoryFn) -> None:
    req = ModelRequest(model="test-model", messages=[Message.user("Hi")])

    auth_transport = httpx.MockTransport(
        lambda _: httpx.Response(401, text='{"error": {"message": "bad key"}}')
    )
    async with make_provider(auth_transport) as provider:
        with pytest.raises(AuthenticationError) as exc_info:
            _ = [ev async for ev in provider.stream(req)]
        assert exc_info.value.retryable is False

    rl_transport = httpx.MockTransport(
        lambda _: httpx.Response(
            429,
            text='{"error": {"message": "slow down"}}',
            headers={"retry-after": "5"},
        )
    )
    async with make_provider(rl_transport) as provider:
        with pytest.raises(RateLimitError) as exc_info:
            _ = [ev async for ev in provider.stream(req)]
        assert exc_info.value.retryable is True
        assert exc_info.value.retry_after == 5.0
