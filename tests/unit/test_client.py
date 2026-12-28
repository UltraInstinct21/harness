import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing

import httpx
import pytest

from rath_cli.client import LLMClient, StreamError, parse_stream_payload


class TrackingByteStream(httpx.AsyncByteStream):
    """Async byte stream that records when HTTPX closes it."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        gate: asyncio.Event | None = None,
    ) -> None:
        self._chunks = chunks
        self._gate = gate
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, chunk in enumerate(self._chunks):
            yield chunk
            if index == 0 and self._gate is not None:
                await self._gate.wait()

    async def aclose(self) -> None:
        self.closed = True


# --- Pure payload parser tests ---


def test_parse_valid_content_chunk() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}'
    )
    assert content == "Hello"
    assert finished is False


def test_parse_empty_content_delta_returns_none() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [{"delta": {"role": "assistant", "content": ""}, '
        '"finish_reason": null}]}'
    )
    assert content is None
    assert finished is False


def test_parse_finish_reason_marks_finished() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [{"delta": {}, "finish_reason": "stop"}]}'
    )
    assert content is None
    assert finished is True


def test_parse_usage_only_chunk_returns_none() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}'
    )
    assert content is None
    assert finished is False


def test_parse_raises_on_malformed_json() -> None:
    with pytest.raises(StreamError, match="Malformed JSON"):
        parse_stream_payload("{not valid json")


def test_parse_raises_on_mid_stream_error() -> None:
    with pytest.raises(StreamError, match="Provider returned error"):
        parse_stream_payload(
            '{"error": {"message": "Provider returned error", "code": 502}}'
        )


# --- Async HTTP client tests (MockTransport) ---


async def test_generate_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Hi!"}}]},
        )

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        result = await client.generate([{"role": "user", "content": "Hello"}])

    assert result == "Hi!"


@pytest.mark.parametrize("status_code", [401, 429, 500])
async def test_generate_http_status_errors(status_code: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "failed"})

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await client.generate([{"role": "user", "content": "Hello"}])

    assert exc_info.value.response.status_code == status_code


async def test_generate_connection_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(httpx.ConnectError):
            await client.generate([{"role": "user", "content": "Hello"}])


async def test_generate_read_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=request)

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(httpx.ReadTimeout):
            await client.generate([{"role": "user", "content": "Hello"}])


async def test_stream_yields_deltas_and_ignores_keepalives_and_usage() -> None:
    raw_stream = TrackingByteStream(
        [
            b": OPENROUTER PROCESSING\n\n",
            b'data: {"choices": [{"delta": {"content": ""}, "finish_reason": null}]}\n\n',
            b'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\n\n',
            b'data: {"choices": [{"delta": {"content": " world"}, "finish_reason": "stop"}]}\n\n',
            b'data: {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}\n\n',
            b"data: [DONE]\n\n",
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        chunks = [
            chunk
            async for chunk in client.stream([{"role": "user", "content": "Hi"}])
        ]

    assert chunks == ["Hello", " world"]
    assert raw_stream.closed is True


async def test_stream_raises_on_interrupted_stream() -> None:
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "Partial"}, "finish_reason": null}]}\n\n',
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    received: list[str] = []
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(StreamError, match="ended unexpectedly"):
            async for chunk in client.stream([{"role": "user", "content": "Hi"}]):
                received.append(chunk)

    assert received == ["Partial"]
    assert raw_stream.closed is True


async def test_stream_raises_on_mid_stream_api_error() -> None:
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "Start"}, "finish_reason": null}]}\n\n',
            b'data: {"error": {"message": "Upstream overloaded", "code": 503}}\n\n',
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(StreamError, match="Upstream overloaded"):
            async for _ in client.stream([{"role": "user", "content": "Hi"}]):
                pass

    assert raw_stream.closed is True


async def test_stream_early_break_with_aclosing_closes_response() -> None:
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "First"}, "finish_reason": null}]}\n\n',
            b'data: {"choices": [{"delta": {"content": "Second"}, "finish_reason": "stop"}]}\n\n',
            b"data: [DONE]\n\n",
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    received: list[str] = []
    async with (
        LLMClient("test-key", "test-model", transport=transport) as client,
        aclosing(client.stream([{"role": "user", "content": "Hi"}])) as stream,
    ):
        async for chunk in stream:
            received.append(chunk)
            break

    assert received == ["First"]
    assert raw_stream.closed is True


async def test_stream_cancellation_closes_response_and_preserves_partial() -> None:
    gate = asyncio.Event()
    first_chunk_received = asyncio.Event()
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\n\n',
            b'data: {"choices": [{"delta": {"content": " never reached"}, "finish_reason": "stop"}]}\n\n',
        ],
        gate=gate,
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    received: list[str] = []

    async def consume(client: LLMClient) -> None:
        async with aclosing(
            client.stream([{"role": "user", "content": "Hi"}])
        ) as stream:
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
    assert raw_stream.closed is True
