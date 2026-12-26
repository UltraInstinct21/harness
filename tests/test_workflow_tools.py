import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from types import TracebackType
from typing import Self

from harness.agent import AgentState
from harness.cli.tui import HarnessTUI
from harness.runtime import LocalRuntime
from harness.tools import (
    AskUserArgs,
    TodoItem,
    ToolRegistry,
    make_ask_user_tool,
    make_todo_write_tool,
    register_builtin_tools,
)
from harness.types import ModelRequest, StreamEvent, ToolCallBlock


class _DummyProvider:
    @property
    def name(self) -> str:
        return "dummy"

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
        if False:
            yield  # pragma: no cover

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
        return None


async def test_todo_write_updates_state_and_validates_ids() -> None:
    state = AgentState()
    reg = ToolRegistry()
    reg.register(
        make_todo_write_tool(on_update=lambda items: setattr(state, "todos", items))
    )

    res = await reg.execute(
        ToolCallBlock(
            id="t1",
            name="todo_write",
            arguments={
                "todos": [
                    {"id": "1", "content": "Inspect repo", "status": "completed"},
                    {"id": "2", "content": "Add tools", "status": "in_progress"},
                    {"id": "3", "content": "Run tests", "status": "pending"},
                ]
            },
        )
    )
    assert res.is_error is False
    assert "Tasks: 1/3 completed (1 in progress)" in res.content
    assert "[x] 1: Inspect repo" in res.content
    assert "[~] 2: Add tools" in res.content
    assert "[ ] 3: Run tests" in res.content
    assert state.todos == [
        TodoItem(id="1", content="Inspect repo", status="completed"),
        TodoItem(id="2", content="Add tools", status="in_progress"),
        TodoItem(id="3", content="Run tests", status="pending"),
    ]

    # Duplicate IDs rejected
    dup = await reg.execute(
        ToolCallBlock(
            id="t2",
            name="todo_write",
            arguments={
                "todos": [
                    {"id": "1", "content": "First", "status": "pending"},
                    {"id": "1", "content": "Dup", "status": "pending"},
                ]
            },
        )
    )
    assert dup.is_error is True
    assert "Duplicate todo id" in dup.content

    # Clearing works cleanly
    cleared = await reg.execute(
        ToolCallBlock(id="t3", name="todo_write", arguments={"todos": []})
    )
    assert cleared.is_error is False
    assert "cleared" in cleared.content
    assert state.todos == []


async def test_ask_user_non_interactive_and_no_timeout() -> None:
    # Default register_builtin_tools omits ask_user when question_handler is None
    # Non-interactive fallback when manually registered
    reg = ToolRegistry()
    reg.register(make_ask_user_tool(None))
    fallback = await reg.execute(
        ToolCallBlock(id="q1", name="ask_user", arguments={"question": "Continue?"})
    )
    assert fallback.is_error is False
    assert "unavailable" in fallback.content

    # no_timeout=True prevents default_timeout from killing a waiting user prompt
    async def slow_answer(args: AskUserArgs) -> str:
        await asyncio.sleep(0.05)
        return "PostgreSQL"

    reg2 = ToolRegistry()
    reg2.register(make_ask_user_tool(slow_answer))
    ans = await reg2.execute(
        ToolCallBlock(
            id="q2",
            name="ask_user",
            arguments={"question": "Which DB?", "options": ["SQLite", "PostgreSQL"]},
        ),
        default_timeout=0.01,
    )
    assert ans.is_error is False
    assert ans.content == "User answer: PostgreSQL"


async def test_tui_interactive_ask_user_and_todo_binding(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    rt = LocalRuntime(tmp_path)
    tools = register_builtin_tools(ToolRegistry(), rt)
    assert "ask_user" not in tools

    tui = HarnessTUI(
        provider=_DummyProvider(),
        provider_name="dummy",
        model_id="test",
        runtime=rt,
        tools=tools,
        permission_mode="workspace",
    )
    tui.bind_interactive_tools()
    assert "ask_user" in tools

    # Preserve draft while answering a numbered option
    tui._input_buffer.text = "my unsent draft"
    ask_task = asyncio.create_task(
        tools.execute(
            ToolCallBlock(
                id="q1",
                name="ask_user",
                arguments={
                    "question": "Pick storage backend?",
                    "options": ["JSONL", "SQLite"],
                },
            )
        )
    )
    await asyncio.sleep(0)
    assert tui._activity.phase == "question"
    assert "Pick storage backend?" in tui._transcript.text

    tui._input_buffer.text = "2"
    tui._submit_input()
    result = await ask_task
    assert result.is_error is False
    assert result.content == "User answer: SQLite"
    assert tui._input_buffer.text == "my unsent draft"
    assert tui._activity.phase != "question"

    # todo_write stays synced even after /new swaps AgentState
    tui._start_new_session()
    todo_res = await tools.execute(
        ToolCallBlock(
            id="td1",
            name="todo_write",
            arguments={
                "todos": [{"id": "a", "content": "Ship it", "status": "in_progress"}]
            },
        )
    )
    assert todo_res.is_error is False
    assert len(tui._ctx.state.todos) == 1
    assert tui._ctx.state.todos[0].id == "a"
    tui.close()
