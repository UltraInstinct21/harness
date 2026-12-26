import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing
from types import TracebackType
from typing import Self

import pytest
from pydantic import BaseModel

from harness.agent import (
    Agent,
    AgentConfig,
    AgentEvent,
    AgentState,
    AgentTextDeltaEvent,
    ExecutionBudget,
    MessageCompletedEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    RunStartedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
    TurnStartedEvent,
    UsageUpdatedEvent,
)
from harness.provider import (
    AuthenticationError,
    ProviderUnavailableError,
    RateLimitError,
)
from harness.tools import Tool, ToolRegistry
from harness.types import (
    MessageEndEvent,
    MessageStartEvent,
    ModelRequest,
    ProviderErrorEvent,
    StreamEvent,
    TextDeltaEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    Usage,
    UsageEvent,
)


class _ScriptedProvider:
    """Deterministic scripted ModelProvider for testing Agent loop behavior."""

    def __init__(self, turns: list[list[StreamEvent] | Exception]) -> None:
        self._turns = list(turns)
        self.requests: list[ModelRequest] = []

    @property
    def name(self) -> str:
        return "scripted"

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(request)
        if not self._turns:
            raise AssertionError("ScriptedProvider ran out of turns")
        step = self._turns.pop(0)
        if isinstance(step, Exception):
            raise step
        for event in step:
            yield event

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class AddArgs(BaseModel):
    a: int
    b: int


class EmptyArgs(BaseModel):
    pass


def _make_add_registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(
        Tool(
            name="add",
            description="Add two integers",
            args_model=AddArgs,
            handler=lambda args: args.a + args.b,
        )
    )
    return reg


async def _collect(agent: Agent, prompt: str, *, state: AgentState | None = None) -> list[AgentEvent]:
    events: list[AgentEvent] = []
    async with aclosing(agent.run(prompt, state=state)) as stream:
        async for ev in stream:
            events.append(ev)
    return events


async def test_direct_text_response() -> None:
    provider = _ScriptedProvider(
        [
            [
                MessageStartEvent(message_id="m1", model="test-model"),
                TextDeltaEvent(text="Hello "),
                TextDeltaEvent(text="world!"),
                UsageEvent(usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15)),
                MessageEndEvent(finish_reason="stop"),
            ]
        ]
    )
    state = AgentState()
    agent = Agent(provider, AgentConfig(model="test-model"))

    events = await _collect(agent, "Hi", state=state)

    assert isinstance(events[0], RunStartedEvent)
    assert isinstance(events[1], TurnStartedEvent)
    assert [e.text for e in events if isinstance(e, AgentTextDeltaEvent)] == [
        "Hello ",
        "world!",
    ]
    assert any(isinstance(e, UsageUpdatedEvent) for e in events)
    assert any(isinstance(e, MessageCompletedEvent) for e in events)

    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "completed"
    assert final.turns == 1
    assert final.final_message is not None
    assert final.final_message.text == "Hello world!"
    assert state.status == "completed"
    assert state.total_usage.total_tokens == 15
    assert len(state.messages) == 2


async def test_multi_step_single_and_parallel_tool_calls() -> None:
    provider = _ScriptedProvider(
        [
            # Turn 1: two parallel tool calls
            [
                ToolCallStartEvent(id="c1", name="add"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"a": 2, "b": 3}'),
                ToolCallEndEvent(id="c1"),
                ToolCallStartEvent(id="c2", name="add"),
                ToolCallDeltaEvent(id="c2", arguments_delta='{"a": 10, "b": 20}'),
                ToolCallEndEvent(id="c2"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 2: final answer using tool results
            [
                TextDeltaEvent(text="Sums are 5 and 30."),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )
    state = AgentState()
    agent = Agent(provider, AgentConfig(model="m"), tools=_make_add_registry())

    events = await _collect(agent, "Compute 2+3 and 10+20", state=state)

    started = [e for e in events if isinstance(e, ToolExecutionStartedEvent)]
    completed = [e for e in events if isinstance(e, ToolExecutionCompletedEvent)]
    assert [e.tool_call.id for e in started] == ["c1", "c2"]
    assert [e.result.content for e in completed] == ["5", "30"]

    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "completed"
    assert final.turns == 2
    assert state.tool_calls_executed == 2
    assert final.final_message is not None
    assert final.final_message.text == "Sums are 5 and 30."


async def test_malformed_and_invalid_tool_calls_allow_model_self_correction() -> None:
    provider = _ScriptedProvider(
        [
            # Turn 1: malformed JSON tool call
            [
                ToolCallStartEvent(id="bad_1", name="add"),
                ToolCallDeltaEvent(id="bad_1", arguments_delta="{not json"),
                ToolCallEndEvent(id="bad_1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 2: unknown tool
            [
                ToolCallStartEvent(id="bad_2", name="missing_tool"),
                ToolCallDeltaEvent(id="bad_2", arguments_delta="{}"),
                ToolCallEndEvent(id="bad_2"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 3: valid recovery
            [
                TextDeltaEvent(text="Recovered!"),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )
    state = AgentState()
    agent = Agent(provider, AgentConfig(model="m"), tools=_make_add_registry())

    events = await _collect(agent, "Try tools", state=state)

    tool_results = [e for e in events if isinstance(e, ToolExecutionCompletedEvent)]
    assert len(tool_results) == 2
    assert tool_results[0].result.is_error is True
    assert "Invalid JSON" in tool_results[0].result.content
    assert tool_results[1].result.is_error is True
    assert "Unknown tool" in tool_results[1].result.content

    # Malformed call feedback is sent as a user message (not an orphan role="tool" message)
    assert any(
        m.role == "user" and "Invalid JSON" in m.text for m in state.messages
    )
    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "completed"
    assert final.turns == 3


async def test_tool_output_truncation() -> None:
    reg = ToolRegistry()
    reg.register(
        Tool(
            name="big",
            description="Big output",
            args_model=EmptyArgs,
            handler=lambda _: "x" * 100,
        )
    )
    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="big"),
                ToolCallEndEvent(id="c1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="done"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    config = AgentConfig(
        model="m",
        budget=ExecutionBudget(max_tool_output_chars=20),
    )
    agent = Agent(provider, config, tools=reg)
    events = await _collect(agent, "run big")

    completed = [e for e in events if isinstance(e, ToolExecutionCompletedEvent)]
    assert completed[0].result.content == ("x" * 20) + "\n...[truncated]"


async def test_budget_max_turns_and_max_tool_calls() -> None:
    # 1. max_turns exhaustion
    infinite_tool_turns = [
        [
            ToolCallStartEvent(id=f"c{i}", name="add"),
            ToolCallDeltaEvent(id=f"c{i}", arguments_delta='{"a": 1, "b": 1}'),
            ToolCallEndEvent(id=f"c{i}"),
            MessageEndEvent(finish_reason="tool_use"),
        ]
        for i in range(5)
    ]
    provider = _ScriptedProvider(infinite_tool_turns)
    state = AgentState()
    agent = Agent(
        provider,
        AgentConfig(model="m", budget=ExecutionBudget(max_turns=2)),
        tools=_make_add_registry(),
    )
    events = await _collect(agent, "loop", state=state)
    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "max_turns"
    assert state.status == "budget_exceeded"

    # 2. max_tool_calls exhaustion rolls back dangling assistant ToolCallBlock
    provider2 = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="add"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"a": 1, "b": 1}'),
                ToolCallEndEvent(id="c1"),
                ToolCallStartEvent(id="c2", name="add"),
                ToolCallDeltaEvent(id="c2", arguments_delta='{"a": 2, "b": 2}'),
                ToolCallEndEvent(id="c2"),
                MessageEndEvent(finish_reason="tool_use"),
            ]
        ]
    )
    state2 = AgentState()
    agent2 = Agent(
        provider2,
        AgentConfig(model="m", budget=ExecutionBudget(max_tool_calls=1)),
        tools=_make_add_registry(),
    )
    events2 = await _collect(agent2, "two calls", state=state2)
    final2 = events2[-1]
    assert isinstance(final2, RunCompletedEvent)
    assert final2.stop_reason == "max_tool_calls"
    assert state2.status == "budget_exceeded"
    # Dangling assistant tool-call turn was rolled back cleanly
    assert len(state2.messages) == 1
    assert state2.messages[0].role == "user"


async def test_budget_max_total_tokens() -> None:
    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="add"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"a": 1, "b": 2}'),
                ToolCallEndEvent(id="c1"),
                UsageEvent(usage=Usage(prompt_tokens=60, completion_tokens=50, total_tokens=110)),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="never reached"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    state = AgentState()
    agent = Agent(
        provider,
        AgentConfig(model="m", budget=ExecutionBudget(max_total_tokens=100)),
        tools=_make_add_registry(),
    )
    events = await _collect(agent, "tokens", state=state)
    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "max_tokens"
    assert state.status == "budget_exceeded"


async def test_provider_retryable_and_fatal_errors() -> None:
    # Retryable 429 succeeds on retry 2
    provider = _ScriptedProvider(
        [
            RateLimitError("slow down", retry_after=0.0),
            ProviderUnavailableError("503"),
            [TextDeltaEvent(text="Success!"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent = Agent(
        provider,
        AgentConfig(model="m", max_provider_retries=2, retry_base_delay=0.0),
    )
    events = await _collect(agent, "retry me")
    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.final_message is not None
    assert final.final_message.text == "Success!"
    assert len(provider.requests) == 3

    # Non-retryable 401 fails immediately without retrying
    provider_fatal = _ScriptedProvider([AuthenticationError("bad key", status_code=401)])
    state_fatal = AgentState()
    agent_fatal = Agent(
        provider_fatal,
        AgentConfig(model="m", max_provider_retries=3, retry_base_delay=0.0),
    )
    events_fatal = await _collect(agent_fatal, "hi", state=state_fatal)
    assert isinstance(events_fatal[-1], RunFailedEvent)
    assert events_fatal[-1].retryable is False
    assert state_fatal.status == "failed"
    assert len(provider_fatal.requests) == 1

    # Mid-stream ProviderErrorEvent emits RunFailedEvent
    provider_mid = _ScriptedProvider(
        [[ProviderErrorEvent(message="upstream died", code="502")]]
    )
    events_mid = await _collect(Agent(provider_mid, AgentConfig(model="m")), "hi")
    assert isinstance(events_mid[-1], RunFailedEvent)
    assert "upstream died" in events_mid[-1].error


async def test_cancellation_during_tool_execution_preserves_valid_state() -> None:
    tool_started = asyncio.Event()

    async def hang_forever(_: EmptyArgs) -> str:
        tool_started.set()
        await asyncio.Event().wait()
        return "unreachable"

    reg = ToolRegistry()
    reg.register(Tool(name="hang", description="", args_model=EmptyArgs, handler=hang_forever))

    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="hang"),
                ToolCallEndEvent(id="c1"),
                MessageEndEvent(finish_reason="tool_use"),
            ]
        ]
    )
    state = AgentState()
    agent = Agent(provider, AgentConfig(model="m"), tools=reg)
    received: list[AgentEvent] = []

    async def runner() -> None:
        async with aclosing(agent.run("run hang", state=state)) as stream:
            async for ev in stream:
                received.append(ev)

    task = asyncio.create_task(runner())
    await tool_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert state.status == "cancelled"
    assert any(isinstance(e, RunCancelledEvent) for e in received)
    # Assistant message with unanswered ToolCallBlock was rolled back cleanly
    assert len(state.messages) == 1
    assert state.messages[0].role == "user"


async def test_long_retry_after_surfaces_without_sleeping() -> None:
    provider = _ScriptedProvider([RateLimitError("slow down", retry_after=4482)])
    async with asyncio.timeout(1):
        events = await _collect(Agent(provider, AgentConfig(model="m")), "hello")
    final = events[-1]
    assert isinstance(final, RunFailedEvent)
    assert "slow down" in final.error and "4482 seconds" in final.error
    assert len(provider.requests) == 1


async def test_default_budget_is_unlimited_turns_and_tool_calls() -> None:
    budget = ExecutionBudget()
    assert budget.max_turns is None
    assert budget.max_tool_calls is None

    # 12 tool turns + 1 final answer turn (exceeds old 10-turn default cleanly)
    turns: list[list[StreamEvent]] = [
        [
            ToolCallStartEvent(id=f"u{i}", name="add"),
            ToolCallDeltaEvent(id=f"u{i}", arguments_delta='{"a": 1, "b": 1}'),
            ToolCallEndEvent(id=f"u{i}"),
            MessageEndEvent(finish_reason="tool_use"),
        ]
        for i in range(12)
    ]
    turns.append([TextDeltaEvent(text="All done"), MessageEndEvent(finish_reason="stop")])

    provider = _ScriptedProvider(turns)
    state = AgentState()
    agent = Agent(provider, AgentConfig(model="m"), tools=_make_add_registry())
    events = await _collect(agent, "run 12 turns", state=state)
    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "completed"
    assert final.turns == 13
    assert state.tool_calls_executed == 12
