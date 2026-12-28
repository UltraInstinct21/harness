import asyncio
from collections.abc import AsyncIterator

from rath_cli.sse import SSEEvent, SSEParser, iter_sse_events


def test_single_data_event() -> None:
    parser = SSEParser()
    events = parser.feed('data: {"text": "hello"}\n\n')
    assert events == [SSEEvent(data='{"text": "hello"}')]


def test_optional_space_after_colon() -> None:
    parser = SSEParser()
    events = parser.feed("data:no-space\n\ndata:  two-spaces\n\n")
    assert events == [
        SSEEvent(data="no-space"),
        SSEEvent(data=" two-spaces"),
    ]


def test_multiline_data_joined_with_newline() -> None:
    parser = SSEParser()
    events = parser.feed("data: line 1\ndata: line 2\ndata: line 3\n\n")
    assert events == [SSEEvent(data="line 1\nline 2\nline 3")]


def test_comments_and_keepalives_ignored() -> None:
    parser = SSEParser()
    events = parser.feed(": OPENROUTER PROCESSING\n\n: keepalive\ndata: ok\n\n")
    assert events == [SSEEvent(data="ok")]


def test_event_id_and_retry_fields() -> None:
    parser = SSEParser()
    raw = (
        "event: content_block_delta\n"
        "id: evt-42\n"
        "retry: 3000\n"
        "unknown: ignored\n"
        "data: payload\n\n"
    )
    assert parser.feed(raw) == [
        SSEEvent(
            data="payload",
            event="content_block_delta",
            id="evt-42",
            retry=3000,
        )
    ]


def test_invalid_retry_and_null_id_ignored() -> None:
    parser = SSEParser()
    raw = "id: bad\0id\nretry: not-a-number\ndata: ok\n\n"
    assert parser.feed(raw) == [SSEEvent(data="ok", id=None, retry=None)]


def test_crlf_line_endings() -> None:
    parser = SSEParser()
    events = parser.feed("event: ping\r\ndata: hello\r\ndata: world\r\n\r\n")
    assert events == [SSEEvent(data="hello\nworld", event="ping")]


def test_split_across_arbitrary_chunks_including_crlf() -> None:
    parser = SSEParser()
    chunks = ["da", "ta: hel", "lo\r", "\n\r", "\ndata: [DONE]\n", "\n"]
    collected: list[SSEEvent] = []
    for chunk in chunks:
        collected.extend(parser.feed(chunk))

    assert collected == [
        SSEEvent(data="hello"),
        SSEEvent(data="[DONE]"),
    ]


def test_incomplete_trailing_event_is_not_dispatched() -> None:
    parser = SSEParser()
    assert parser.feed("data: partial") == []
    assert parser.feed("\ndata: still-no-blank-line\n") == []


def test_iter_sse_events_async() -> None:
    async def fake_chunks() -> AsyncIterator[str]:
        for part in ["event: msg\n", "data: one\n\n", "data: two\n\n"]:
            yield part

    async def collect() -> list[SSEEvent]:
        return [event async for event in iter_sse_events(fake_chunks())]

    assert asyncio.run(collect()) == [
        SSEEvent(data="one", event="msg"),
        SSEEvent(data="two"),
    ]
