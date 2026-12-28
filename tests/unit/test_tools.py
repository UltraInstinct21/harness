import asyncio
import json
import time
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import BaseModel

from rath_cli.provider import AnthropicProvider, OpenAICompatibleProvider
from rath_cli.tools import (
    StreamAccumulator,
    Tool,
    ToolRegistry,
    accumulate_stream,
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
    Usage,
    UsageEvent,
)


class AddArgs(BaseModel):
    a: int
    b: int


class EmptyArgs(BaseModel):
    pass


class OutputModel(BaseModel):
    sum: int


# --- Tool tests (Stage 4.2) ---


async def test_tool_spec_and_sync_async_invoke() -> None:
    sync_tool = Tool(
        name="add",
        description="Add two integers",
        args_model=AddArgs,
        handler=lambda args: args.a + args.b,
    )
    async def async_add(args: AddArgs) -> OutputModel:
        return OutputModel(sum=args.a + args.b)

    async_tool = Tool(
        name="async_add",
        description="Async add",
        args_model=AddArgs,
        handler=async_add,
    )

    spec = sync_tool.spec
    assert spec.name == "add"
    assert spec.description == "Add two integers"
    assert spec.input_schema["type"] == "object"
    required = spec.input_schema["required"]
    assert isinstance(required, list) and set(required) == {"a", "b"}

    assert await sync_tool.invoke({"a": 2, "b": 3}) == "5"
    assert json.loads(await async_tool.invoke({"a": 2, "b": 3})) == {"sum": 5}


@pytest.mark.parametrize("invalid_model", [dict, str])
def test_tool_rejects_non_pydantic_models(invalid_model) -> None:
    with pytest.raises(TypeError, match="BaseModel"):
        Tool(
            name="ok", description="", args_model=invalid_model, handler=lambda _: None
        )


def test_tool_post_init_validation() -> None:
    with pytest.raises(ValueError, match="Invalid tool name"):
        Tool(name="bad name!", description="", args_model=EmptyArgs, handler=lambda _: None)

    with pytest.raises(ValueError, match="timeout"):
        Tool(
            name="ok",
            description="",
            args_model=EmptyArgs,
            handler=lambda _: None,
            timeout=0,
        )


# --- ToolRegistry & error normalization tests (Stages 4.3 & 4.5) ---


def test_registry_registration_lookup_and_overwrite() -> None:
    reg = ToolRegistry()
    t1 = Tool(name="b_tool", description="B", args_model=EmptyArgs, handler=lambda _: "b1")
    t2 = Tool(name="a_tool", description="A", args_model=EmptyArgs, handler=lambda _: "a1")

    reg.register(t1)
    reg.register(t2)

    assert len(reg) == 2
    assert "a_tool" in reg
    assert "missing" not in reg
    assert reg.get("a_tool") is t2
    assert reg.get("missing") is None
    assert reg.list_tools() == ["a_tool", "b_tool"]
    assert [s.name for s in reg.to_specs()] == ["a_tool", "b_tool"]

    with pytest.raises(ValueError, match="already registered"):
        reg.register(t1)

    t1_v2 = Tool(name="b_tool", description="B2", args_model=EmptyArgs, handler=lambda _: "b2")
    reg.register(t1_v2, overwrite=True)
    assert reg.get("b_tool") is t1_v2


async def test_registry_execute_success_and_normalized_errors() -> None:
    reg = ToolRegistry()
    reg.register(
        Tool(
            name="add",
            description="Add",
            args_model=AddArgs,
            handler=lambda args: {"result": args.a + args.b},
        )
    )
    reg.register(
        Tool(
            name="boom",
            description="Fails",
            args_model=EmptyArgs,
            handler=lambda _: (_ for _ in ()).throw(RuntimeError("disk full")),
        )
    )

    ok = await reg.execute(ToolCallBlock(id="c1", name="add", arguments={"a": 4, "b": 6}))
    assert ok.tool_call_id == "c1"
    assert ok.is_error is False
    assert json.loads(ok.content) == {"result": 10}

    unknown = await reg.execute(ToolCallBlock(id="c2", name="nope", arguments={}))
    assert unknown.is_error is True
    assert "Unknown tool 'nope'" in unknown.content

    invalid = await reg.execute(ToolCallBlock(id="c3", name="add", arguments={"a": "bad"}))
    assert invalid.is_error is True
    assert "Invalid arguments for tool 'add'" in invalid.content

    crashed = await reg.execute(ToolCallBlock(id="c4", name="boom", arguments={}))
    assert crashed.is_error is True
    assert "RuntimeError" in crashed.content
    assert "disk full" in crashed.content


async def test_registry_timeouts_and_cancellation() -> None:
    reg = ToolRegistry()

    async def slow_async(_: EmptyArgs) -> str:
        await asyncio.sleep(5)
        return "done"

    def slow_sync(_: EmptyArgs) -> str:
        time.sleep(0.3)
        return "done"

    reg.register(
        Tool(
            name="slow_async",
            description="Slow async",
            args_model=EmptyArgs,
            handler=slow_async,
            timeout=0.02,
        )
    )
    reg.register(
        Tool(
            name="slow_sync",
            description="Slow sync",
            args_model=EmptyArgs,
            handler=slow_sync,
        )
    )

    res_async = await reg.execute(ToolCallBlock(id="t1", name="slow_async", arguments={}))
    assert res_async.is_error is True
    assert "timed out" in res_async.content

    res_sync = await reg.execute(
        ToolCallBlock(id="t2", name="slow_sync", arguments={}),
        default_timeout=0.02,
    )
    assert res_sync.is_error is True
    assert "timed out" in res_sync.content

    with pytest.raises(ValueError, match="default_timeout"):
        await reg.execute(
            ToolCallBlock(id="t3", name="missing", arguments={}),
            default_timeout=0,
        )

    # CancelledError must propagate, never be swallowed as a ToolResultBlock.
    started = asyncio.Event()

    async def wait_forever(_: EmptyArgs) -> str:
        started.set()
        await asyncio.Event().wait()
        return "unreachable"

    reg.register(
        Tool(name="forever", description="", args_model=EmptyArgs, handler=wait_forever)
    )
    task = asyncio.create_task(
        reg.execute(ToolCallBlock(id="c_cancel", name="forever", arguments={}))
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# --- StreamAccumulator tests (Stage 4.4) ---


async def test_accumulator_parallel_tool_calls_text_and_usage() -> None:
    async def events() -> AsyncIterator[StreamEvent]:
        yield MessageStartEvent(message_id="m1", model="claude")
        yield UsageEvent(usage=Usage(prompt_tokens=20, completion_tokens=0, total_tokens=20))
        yield TextDeltaEvent(text="Let me ")
        yield TextDeltaEvent(text="calculate.")
        yield ToolCallStartEvent(id="c1", name="add")
        yield ToolCallStartEvent(id="c2", name="ping")
        yield ToolCallDeltaEvent(id="c1", arguments_delta='{"a": 1')
        yield ToolCallDeltaEvent(id="c1", arguments_delta=', "b": 2}')
        yield ToolCallEndEvent(id="c1")
        yield ToolCallEndEvent(id="c2")  # empty args -> {}
        yield UsageEvent(usage=Usage(completion_tokens=7))
        yield MessageEndEvent(finish_reason="tool_use")

    resp = await accumulate_stream(events())

    assert resp.message_id == "m1"
    assert resp.model == "claude"
    assert resp.finish_reason == "tool_use"
    assert resp.usage == Usage(prompt_tokens=20, completion_tokens=7, total_tokens=27)
    assert resp.malformed_tool_calls == ()
    assert resp.message.content == [
        TextBlock(text="Let me calculate."),
        ToolCallBlock(id="c1", name="add", arguments={"a": 1, "b": 2}),
        ToolCallBlock(id="c2", name="ping", arguments={}),
    ]
    assert len(resp.tool_calls) == 2


def test_accumulator_malformed_and_unclosed_tool_calls() -> None:
    acc = StreamAccumulator()
    acc.feed(ToolCallStartEvent(id="bad_json", name="add"))
    acc.feed(ToolCallDeltaEvent(id="bad_json", arguments_delta="{not json"))
    acc.feed(ToolCallEndEvent(id="bad_json"))

    acc.feed(ToolCallStartEvent(id="not_dict", name="add"))
    acc.feed(ToolCallDeltaEvent(id="not_dict", arguments_delta="[1, 2]"))
    acc.feed(ToolCallEndEvent(id="not_dict"))

    acc.feed(ToolCallStartEvent(id="unclosed", name="add"))
    acc.feed(ToolCallDeltaEvent(id="unclosed", arguments_delta='{"a": 1}'))
    acc.feed(ProviderErrorEvent(message="cut short", code="500"))

    resp = acc.build()
    assert resp.tool_calls == []
    assert resp.error == ProviderErrorEvent(message="cut short", code="500")
    assert [m.id for m in resp.malformed_tool_calls] == [
        "bad_json",
        "not_dict",
        "unclosed",
    ]

    result_block = resp.malformed_tool_calls[0].to_tool_result()
    assert result_block.tool_call_id == "bad_json"
    assert result_block.is_error is True
    assert "Invalid JSON" in result_block.content


async def test_accumulate_stream_accepts_plain_async_iterator() -> None:
    class PlainIter:
        def __init__(self, items: list[StreamEvent]) -> None:
            self._items = iter(items)

        def __aiter__(self) -> AsyncIterator[StreamEvent]:
            return self

        async def __anext__(self) -> StreamEvent:
            try:
                return next(self._items)
            except StopIteration as exc:
                raise StopAsyncIteration from exc

    resp = await accumulate_stream(
        PlainIter([TextDeltaEvent(text="ok"), MessageEndEvent(finish_reason="stop")])
    )
    assert resp.message.text == "ok"


# --- Provider tool serialization & end-to-end tool-calling round trip ---


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        return None


async def test_end_to_end_openai_tool_calling_round_trip() -> None:
    reg = ToolRegistry()
    reg.register(
        Tool(
            name="add",
            description="Add two integers",
            args_model=AddArgs,
            handler=lambda args: args.a + args.b,
        )
    )

    captured_bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_bodies.append(body)
        if len(captured_bodies) == 1:
            return httpx.Response(
                200,
                stream=_ChunkStream(
                    [
                        b'data: {"id":"m1","model":"gpt-4o","choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"add","arguments":"{\\"a\\": 2, \\"b\\": 3}"}}]}}]}\n\n',
                        b'data: {"id":"m1","model":"gpt-4o","choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                ),
            )
        return httpx.Response(
            200,
            stream=_ChunkStream(
                [
                    b'data: {"id":"m2","model":"gpt-4o","choices":[{"delta":{"content":"2 + 3 = 5"},"finish_reason":"stop"}]}\n\n',
                    b"data: [DONE]\n\n",
                ]
            ),
        )

    transport = httpx.MockTransport(handler)
    messages: list[Message] = [Message.user("What is 2 + 3?")]

    async with OpenAICompatibleProvider("sk-test", transport=transport) as provider:
        turn1 = await accumulate_stream(
            provider.stream(
                ModelRequest(model="gpt-4o", messages=messages, tools=reg.to_specs())
            )
        )
        assert turn1.finish_reason == "tool_use"
        assert len(turn1.tool_calls) == 1

        messages.append(turn1.message)
        tool_result = await reg.execute(turn1.tool_calls[0])
        assert tool_result.content == "5"
        messages.append(Message.tool_result(tool_result))

        turn2 = await accumulate_stream(
            provider.stream(
                ModelRequest(model="gpt-4o", messages=messages, tools=reg.to_specs())
            )
        )

    assert turn2.finish_reason == "stop"
    assert turn2.message.text == "2 + 3 = 5"
    assert captured_bodies[0]["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "add",
                "description": "Add two integers",
                "parameters": AddArgs.model_json_schema(),
            },
        }
    ]


async def test_anthropic_serializes_request_tools() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            stream=_ChunkStream(
                [
                    b'event: message_start\ndata: {"type":"message_start","message":{"id":"m1","model":"claude"}}\n\n',
                    b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n',
                    b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
                ]
            ),
        )

    tool = Tool(name="add", description="Add", args_model=AddArgs, handler=lambda a: a.a + a.b)
    transport = httpx.MockTransport(handler)
    async with AnthropicProvider("sk-ant", transport=transport) as provider:
        _ = await accumulate_stream(
            provider.stream(
                ModelRequest(
                    model="claude",
                    messages=[Message.user("Hi")],
                    tools=[tool.spec],
                )
            )
        )

    body = captured["body"]
    assert isinstance(body, dict)
    assert body["tools"] == [
        {
            "name": "add",
            "description": "Add",
            "input_schema": AddArgs.model_json_schema(),
        }
    ]
