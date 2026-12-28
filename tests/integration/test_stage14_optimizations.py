"""Stage 14.4 tests: parallel read-only tool batches, head-tail truncation, error recovery hints, and compaction dedup."""

from __future__ import annotations

import asyncio

from rath_cli.agent import (
    DEFAULT_CODING_SYSTEM_PROMPT,
    SAFE_PARALLEL_TOOLS,
    Agent,
    AgentConfig,
    AgentState,
    ExecutionBudget,
    RunCancelledEvent,
    RunCompletedEvent,
    ToolExecutionCompletedEvent,
)
from rath_cli.context import summarize
from rath_cli.permissions import PermissionPolicy
from rath_cli.tools import ToolRegistry, tool
from rath_cli.types import (
    Message,
    MessageEndEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultBlock,
)
from tests.fixtures.providers import ScriptedProvider


async def test_head_tail_truncation_preserves_tail_error_summary() -> None:
    @tool(name="run_build", description="Return verbose build output with final error")
    def run_build() -> str:
        head = "HEADER_START: compiling 200 files\n"
        middle = ("compiling module...\n" * 50)
        tail = "\nFINAL_ERROR: AssertionError in test_auth.py:42"
        return head + middle + tail

    provider = ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="b1", name="run_build"),
                ToolCallDeltaEvent(id="b1", arguments_delta="{}"),
                ToolCallEndEvent(id="b1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="Saw error."), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent = Agent(
        provider,
        AgentConfig(
            model="gpt-4o",
            budget=ExecutionBudget(max_tool_output_chars=180),
        ),
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent.register_tool(run_build)

    events = [ev async for ev in agent.run("build")]
    res = next(
        ev.result for ev in events if isinstance(ev, ToolExecutionCompletedEvent)
    )
    assert "HEADER_START" in res.content
    assert "FINAL_ERROR: AssertionError in test_auth.py:42" in res.content
    assert "truncated" in res.content


async def test_parallel_read_only_tools_run_concurrently_and_preserve_order() -> None:
    barrier = asyncio.Barrier(3)
    completion_order: list[str] = []

    @tool(name="fast_read", description="Read concurrently", read_only=True)
    async def fast_read(label: str, delay_ms: int = 0) -> str:
        # All 3 calls MUST enter concurrently to pass the barrier!
        await asyncio.wait_for(barrier.wait(), timeout=2.0)
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)
        completion_order.append(label)
        return f"content:{label}"

    provider = ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="r1", name="fast_read"),
                ToolCallDeltaEvent(
                    id="r1", arguments_delta='{"label":"first","delay_ms":40}'
                ),
                ToolCallEndEvent(id="r1"),
                ToolCallStartEvent(id="r2", name="fast_read"),
                ToolCallDeltaEvent(
                    id="r2", arguments_delta='{"label":"second","delay_ms":10}'
                ),
                ToolCallEndEvent(id="r2"),
                ToolCallStartEvent(id="r3", name="fast_read"),
                ToolCallDeltaEvent(
                    id="r3", arguments_delta='{"label":"third","delay_ms":0}'
                ),
                ToolCallEndEvent(id="r3"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="Read all 3."), MessageEndEvent(finish_reason="stop")],
        ]
    )
    state = AgentState()
    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o", parallel_tool_execution=True),
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent.register_tool(fast_read)

    events = [ev async for ev in agent.run("read 3 files", state=state)]
    assert isinstance(events[-1], RunCompletedEvent)

    # Even though "third" finishes before "first", results & messages stay in exact call order!
    completed = [
        ev.result for ev in events if isinstance(ev, ToolExecutionCompletedEvent)
    ]
    assert [r.tool_call_id for r in completed] == ["r1", "r2", "r3"]
    assert [r.content for r in completed] == [
        "content:first",
        "content:second",
        "content:third",
    ]
    tool_msgs = [m for m in state.messages if m.role == "tool"]
    tool_ids = [
        b.tool_call_id
        for m in tool_msgs
        for b in m.content
        if isinstance(b, ToolResultBlock)
    ]
    assert tool_ids == ["r1", "r2", "r3"]


async def test_mutating_tools_and_sequential_mode_never_overlap() -> None:
    active = 0
    max_concurrent = 0

    @tool(name="mutate_file", description="Non-read-only mutation", read_only=False)
    async def mutate_file(item: str) -> str:
        nonlocal active, max_concurrent
        active += 1
        max_concurrent = max(max_concurrent, active)
        await asyncio.sleep(0.02)
        active -= 1
        return f"mutated:{item}"

    provider = ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="m1", name="mutate_file"),
                ToolCallDeltaEvent(id="m1", arguments_delta='{"item":"a"}'),
                ToolCallEndEvent(id="m1"),
                ToolCallStartEvent(id="m2", name="mutate_file"),
                ToolCallDeltaEvent(id="m2", arguments_delta='{"item":"b"}'),
                ToolCallEndEvent(id="m2"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="Done."), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o", parallel_tool_execution=True),
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent.register_tool(mutate_file)
    events = [ev async for ev in agent.run("mutate two")]
    assert isinstance(events[-1], RunCompletedEvent)
    assert max_concurrent == 1


async def test_parallel_batch_cancellation_cleans_up_state() -> None:
    started = asyncio.Event()

    @tool(name="slow_read", description="Slow read", read_only=True)
    async def slow_read(idx: int) -> str:
        started.set()
        await asyncio.Event().wait()
        return str(idx)

    provider = ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="p1", name="slow_read"),
                ToolCallDeltaEvent(id="p1", arguments_delta='{"idx":1}'),
                ToolCallEndEvent(id="p1"),
                ToolCallStartEvent(id="p2", name="slow_read"),
                ToolCallDeltaEvent(id="p2", arguments_delta='{"idx":2}'),
                ToolCallEndEvent(id="p2"),
                MessageEndEvent(finish_reason="tool_use"),
            ]
        ]
    )
    state = AgentState()
    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o", parallel_tool_execution=True),
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent.register_tool(slow_read)

    seen: list[object] = []

    async def _drive() -> None:
        async for ev in agent.run("parallel hang", state=state):
            seen.append(ev)

    task = asyncio.create_task(_drive())
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert state.status == "cancelled"
    assert any(isinstance(ev, RunCancelledEvent) for ev in seen)
    # No dangling assistant ToolCallBlocks left behind
    assert len(state.messages) == 1
    assert state.messages[0].role == "user"


async def test_actionable_error_recovery_hints_for_unknown_and_invalid_tools() -> None:
    registry = ToolRegistry()

    @tool(name="read_file", description="Read a file")
    def read_file(path: str, start_line: int = 1) -> str:
        return f"{path}:{start_line}"

    registry.register(read_file)

    # Typo in tool name gets close-match suggestion
    unknown_res = await registry.execute(
        ToolCallBlock(id="u1", name="read_fil", arguments={"path": "a.py"})
    )
    assert unknown_res.failed is True
    assert "Did you mean: read_file?" in unknown_res.content

    # Missing required field gets expected field names hint
    invalid_res = await registry.execute(
        ToolCallBlock(id="u2", name="read_file", arguments={})
    )
    assert invalid_res.failed is True
    assert "Expected fields: path, start_line." in invalid_res.content


def test_compaction_summary_deduplicates_repeated_lines_and_exports_prompt() -> None:
    msgs = [
        Message.tool_result(
            ToolResultBlock(tool_call_id="1", content="File not found", is_error=True)
        ),
        Message.tool_result(
            ToolResultBlock(tool_call_id="2", content="File not found", is_error=True)
        ),
        Message.tool_result(
            ToolResultBlock(tool_call_id="3", content="Fixed!", is_error=False)
        ),
    ]
    digest = summarize(msgs, limit=500)
    assert digest.count("failed: File not found") == 1
    assert "result: Fixed!" in digest
    assert "read_file" in SAFE_PARALLEL_TOOLS
    assert "edit_file" in DEFAULT_CODING_SYSTEM_PROMPT
