"""Offline regression coverage for live tool review, usage and session replay."""

import asyncio
import json
import subprocess
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from prompt_toolkit.formatted_text.utils import fragment_list_to_text
from prompt_toolkit.utils import get_cwidth

from rath_cli.agent import Agent, AgentConfig, AgentState, RunCompletedEvent
from rath_cli.agent.events import RunMetrics
from rath_cli.cli.review import approval_review, numbered_patch, workspace_changes
from rath_cli.cli.sessions import Conversation
from rath_cli.cli.tui import HarnessTUI
from rath_cli.cli.tui_state import checklist, timing_summary
from rath_cli.cli.tui_transcript import ToolOutputBlock
from rath_cli.context import ContextBuilder
from rath_cli.permissions import PermissionPolicy
from rath_cli.provider.base import RateLimitError
from rath_cli.provider.zen.calls import ZenCalls
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore, MessageEntry, Metadata, Outcome, RunEnd
from rath_cli.tools import ToolRegistry, register_builtin_tools
from rath_cli.tools.builtin import _build_unified_diff, diff_counts
from rath_cli.tools.workflow import TodoItem
from rath_cli.types import (
    Message,
    MessageEndEvent,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultBlock,
    Usage,
)
from tests.fixtures.providers import ScriptedProvider, StubProvider


@pytest.fixture
def tui(tmp_path):
    runtime = LocalRuntime(tmp_path)
    ui = HarnessTUI(
        provider=ScriptedProvider(name="test"),
        provider_name="test",
        model_id="m",
        runtime=runtime,
        permission_mode="ask",
        tools=register_builtin_tools(ToolRegistry(), runtime),
    )
    ui.bind_interactive_tools()
    yield ui
    ui.close()


async def test_checklist_live_replace_clear_and_error(tui):
    async def update(items):
        return await tui._ctx.tools.execute(
            ToolCallBlock(id="one", name="todo_write", arguments={"todos": items})
        )

    assert not tui._checklist()
    a = {"id": "1", "content": "Fix fee", "status": "in_progress"}
    b = {"id": "2", "content": "Run checks", "status": "pending"}
    await update([a, b])
    text = fragment_list_to_text(tui._checklist())
    assert "[~] Fix fee" in text and "[ ] Run checks" in text
    assert (await update([a, a])).is_error
    assert fragment_list_to_text(tui._checklist()) == text
    tui._show_todos()
    tui._review.create_content(80, 10)
    await update([{**a, "status": "completed"}, {**b, "status": "in_progress"}])
    text = fragment_list_to_text(tui._checklist())
    assert "1/2" in text and "[x] Fix fee" in text and "[~] Run checks" in text
    assert "1/2" in tui._review.document.body.plain
    view = tui._review.create_content(80, 10)
    assert "1/2" in fragment_list_to_text(view.get_line(0))
    await update([])
    assert "cleared" in tui._review.document.body.plain
    assert not tui._checklist()


def test_checklist_small_terminal_keeps_active_visible():
    tasks = [
        TodoItem(
            id=str(i),
            content=f"Task {i} " + ("界" * 60) + "\n\x1b[2J",
            status="in_progress" if i == 39 else "pending",
        )
        for i in range(50)
    ]
    assert "[~] Task 39" in fragment_list_to_text(checklist(tasks, 40, 10))
    text = fragment_list_to_text(checklist(tasks, 40, 16))
    assert "[~] Task 39" in text and "more" in text
    assert "\x1b" not in text and len(text.splitlines()) <= 3
    assert all(get_cwidth(line) <= 40 for line in text.splitlines())


@pytest.mark.parametrize(
    ("before", "after"), [("old", "new"), ("x\n", "++x\n"), ("--x\n", "++y\n")]
)
def test_patch_numbers_missing_newline_and_header_like_content(before, after):
    patch = _build_unified_diff("a.py", before, after)
    assert diff_counts(patch) == (1, 1)
    text = numbered_patch(patch).plain
    assert "1 -" + before.rstrip() in text and "1 +" + after.rstrip() in text
    if not before.endswith("\n"):
        assert text.count("No newline") == 2


async def wait_review(tui, prior=None):
    async with asyncio.timeout(3):
        while tui._approval_future is None or tui._approval_future is prior:
            await asyncio.sleep(0.001)
    return tui._approval_future


async def test_approval_stale_review_and_deny_preserve_files(tui, tmp_path):
    path = tmp_path / "code.py"
    path.write_text("one\n")
    call = ToolCallBlock(
        id="a",
        name="edit_file",
        arguments={"path": "code.py", "old_text": "one", "new_text": "two"},
    )
    task = asyncio.create_task(
        tui._ctx.tools.execute(call, permission_policy=tui._ctx.policy)
    )
    first = await wait_review(tui)
    assert "1 +two" in tui._review.document.body.plain
    path.write_text("one\n# concurrent change\n")
    first.set_result("allow_once")
    second = await wait_review(tui, first)
    assert "Changed on disk" in tui._review.document.title
    assert path.read_text().startswith("one")
    second.set_result("allow_once")
    result = await task
    assert result.details.approval_ms > 0
    assert path.read_text() == "two\n# concurrent change\n"
    assert tui._review.document is None
    write = ToolCallBlock(
        id="b", name="write_file", arguments={"path": "code.py", "content": "replaced"}
    )
    task = asyncio.create_task(
        tui._ctx.tools.execute(write, permission_policy=tui._ctx.policy)
    )
    future = await wait_review(tui)
    assert "Overwrite" in tui._review.document.title
    future.set_result("deny")
    assert (await task).is_error and path.read_text().startswith("two")


async def test_review_new_file_and_shell(tui, tmp_path):
    review = await approval_review(
        ToolCallBlock(
            id="n", name="write_file", arguments={"path": "new.txt", "content": "first"}
        ),
        tui._runtime,
        can_read=True,
    )
    assert review.title == "Create new.txt" and "1 +first" in review.body.plain
    assert not (tmp_path / "new.txt").exists()
    call = ToolCallBlock(
        id="s",
        name="shell",
        arguments={"command": "echo " + ("a" * 200) + " END_MARKER"},
    )
    review = await approval_review(call, tui._runtime, can_read=True)
    assert "END_MARKER" in review.body.plain and str(tmp_path) in review.body.plain
    call = ToolCallBlock(id="s", name="shell", arguments={"command": "echo \x1b[2J"})
    review = await approval_review(call, tui._runtime, can_read=True)
    assert "\\u001b[2J" in review.body.plain
    result = await tui._ctx.tools.execute(
        ToolCallBlock(
            id="f", name="shell", arguments={"command": "echo failure >&2 && exit 7"}
        )
    )
    block = ToolOutputBlock("shell", result)
    assert result.details.exit_code == 7 and result.failed and not result.is_error
    assert (
        "× shell" in block.header().plain and "exit 7 failure" in block.header().plain
    )


def test_group_and_navigate_all_retained_output(tui):
    for i in range(2):
        block = ToolOutputBlock(
            "read_file",
            ToolResultBlock(
                tool_call_id=str(i),
                content="\n".join(f"line {j}" for j in range(1, 401)),
            ),
            arguments={"path": f"{i}.txt"},
        )
        tui._transcript.append_block(block)
    assert len(tui._transcript.tools()) == 1 and "Explored" in tui._transcript.text
    tui._toggle_latest_tool()
    assert "line 225" in tui._transcript.text and "Ctrl+F" in tui._transcript.text
    tui._review_tool()
    review = tui._review
    review.create_content(80, 10)
    review.scroll(10000)
    content = review.create_content(80, 10)
    assert "line 400" in fragment_list_to_text(content.get_line(content.line_count - 1))
    tui._review_tool(raw=True)
    assert '"path": "1.txt"' in review.document.body.plain


def test_workspace_review_distinguishes_index_and_session(tmp_path):
    assert "unavailable" in workspace_changes(tmp_path).plain
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a").write_text("staged\n")
    subprocess.run(["git", "add", "a"], cwd=tmp_path, check=True)
    (tmp_path / "a").write_text("unstaged\n")
    (tmp_path / "other").write_text("x")
    text = workspace_changes(tmp_path).plain
    assert "Staged · against empty tree" in text and "1 +staged" in text
    assert (
        "Unstaged · against index" in text and "1 +unstaged" in text and "other" in text
    )


@pytest.mark.parametrize(
    ("count", "duration", "expected"),
    [(3, 1.7744, "1.7"), (1462, 9.9477, "147"), (503, 10.51076, "47.9")],
)
def test_recorded_zen_rates(count, duration, expected):
    metrics = RunMetrics(
        elapsed=duration + 20,
        model=duration,
        approval=20,
        complete=True,
        usage=Usage(completion_tokens=count),
    )
    assert f"{expected} tok/s model avg" in timing_summary(metrics)
    assert metrics.model_copy(update={"model": 0}).rate is None
    assert "tok/s" not in timing_summary(metrics.model_copy(update={"complete": False}))


async def test_agent_clock_and_replay(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(
        "rath_cli.agent.loop.time", SimpleNamespace(monotonic=lambda: clock.now)
    )
    monkeypatch.setattr(
        "rath_cli.tools.registry.time", SimpleNamespace(monotonic=lambda: clock.now)
    )

    class Provider(StubProvider):
        calls = 0

        async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
            self.calls += 1
            clock.now += 2
            if self.calls == 1:
                yield ToolCallStartEvent(id="t", name="todo_write")
                yield ToolCallDeltaEvent(
                    id="t", arguments_delta='{"todos":[{"id":"x","content":"Test"}]}'
                )
                yield ToolCallEndEvent(id="t")
            else:
                yield TextDeltaEvent(text="OK")
            usage = Usage.model_validate(
                {
                    "completion_tokens": 3,
                    "prompt_tokens": 5,
                    "prompt_tokens_details": {"cached_tokens": 2},
                    "completion_tokens_details": {"reasoning_tokens": 1},
                }
            )
            yield MessageEndEvent(finish_reason="stop", usage=usage)

    def approve(call):
        clock.now += 10
        return "allow_once"

    tools = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))
    policy = PermissionPolicy(
        mode="ask", read_only_tools=set(), approval_handler=approve
    )
    agent = Agent(
        Provider(), AgentConfig(model="m"), tools=tools, permission_policy=policy
    )
    state = AgentState()
    state.record_usage(Usage(completion_tokens=100))
    store = JsonlSessionStore(tmp_path / "sessions")
    conversation = Conversation(store, tmp_path)
    conversation.prepare(state, "test", "m")
    async for event in agent.run("start", state=state):
        conversation.record(event, state)
    assert isinstance(event, RunCompletedEvent)
    metrics = event.metrics
    assert metrics is not None
    assert metrics.first_tool == 2 and metrics.first_text == 14
    assert metrics.approval == 10 and metrics.tools == 0 and metrics.model == 4
    assert metrics.rate == 1.5 and metrics.usage.completion_tokens == 6
    assert metrics.usage.cached_tokens == 4 and metrics.usage.reasoning_tokens == 2
    assert event.total_usage.completion_tokens == 106
    replayed = store.resume(state.session_id)
    assert replayed.todos == state.todos and replayed.todos[0].content == "Test"
    assert replayed.summaries[len(replayed.messages)] == metrics


def test_cancelled_prompt_on_branch_and_resume(tmp_path):
    store = JsonlSessionStore(tmp_path / "sessions")
    tree = store.create(Metadata(workspace=str(tmp_path), model="m", provider="test"))

    def add(entry):
        store.append(tree.root.id, entry)
        return entry.id

    previous = add(MessageEntry(parent_id=tree.root.id, data=Message.user("retained")))
    prompt = add(
        MessageEntry(parent_id=previous, prompt=True, data=Message.user("cancel me"))
    )
    outcome = add(
        RunEnd(parent_id=prompt, data=Outcome(run_id=uuid4().hex, reason="cancelled"))
    )
    branch = store.branch(tree.root.id, outcome)
    state = branch.resume()
    state.messages.append(Message.user("new request"))
    builder = ContextBuilder.create(AgentConfig(model="m"), None, [])
    assert [m.text for m in builder.request(state).messages] == [
        "retained",
        "new request",
    ]
    assert state.messages[1].text == "cancel me"
    builder.compact(state, force=True)
    assert "cancel me" not in state.summary


@pytest.mark.parametrize(
    ("name", "args", "local", "expected"),
    [
        (
            "read",
            {"path": "a", "offset": 3, "limit": 2},
            "read_file",
            {"path": "a", "start_line": 3, "end_line": 4},
        ),
        (
            "shell",
            {"command": "pwd", "workdir": ".", "timeout": 5000},
            "shell",
            {"command": "pwd", "cwd": ".", "timeout": 5},
        ),
        (
            "edit",
            {"oldString": "a", "newString": "b", "path": "file"},
            "edit_file",
            {"old_text": "a", "new_text": "b", "path": "file"},
        ),
        ("local", {"timeout": 30}, "shell", {"timeout": 30}),
        ("execute", {"code": "1"}, "execute", {"code": "1"}),
    ],
)
def test_zen_native_calls(name, args, local, expected):
    adapter = ZenCalls({"local": "shell", "reader": "read_file", "editor": "edit_file"})
    events = []
    wire = json.dumps(args)
    for event in (
        ToolCallStartEvent(id="c", name=name),
        ToolCallDeltaEvent(id="c", arguments_delta=wire[:5]),
        ToolCallDeltaEvent(id="c", arguments_delta=wire[5:]),
        ToolCallEndEvent(id="c"),
    ):
        events.extend(adapter.adapt(event))
    assert isinstance(events[0], ToolCallStartEvent)
    assert events[0].name == local
    assert (
        json.loads(
            "".join(
                e.arguments_delta for e in events if isinstance(e, ToolCallDeltaEvent)
            )
        )
        == expected
    )


async def test_cancel_before_output_then_retry_without_usage(monkeypatch):
    ready = asyncio.Event()
    state = AgentState()
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(
        "rath_cli.agent.loop.time", SimpleNamespace(monotonic=lambda: clock.now)
    )

    class Provider(StubProvider):
        calls = 0

        async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
            self.calls += 1
            if self.calls == 1:
                ready.set()
                await asyncio.Event().wait()
            assert [m.text for m in request.messages] == ["new instruction"]
            if self.calls == 2:
                clock.now += 5
                raise RateLimitError("try again", retry_after=0)
            clock.now += 2
            yield TextDeltaEvent(text="OK")
            yield MessageEndEvent(finish_reason="stop")

    agent = Agent(Provider(), AgentConfig(model="m"))

    async def run(prompt):
        return [event async for event in agent.run(prompt, state=state)]

    task = asyncio.create_task(run("cancel this"))
    await asyncio.wait_for(ready.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert state.cancelled == {0} and state.messages[0].text == "cancel this"
    event = (await run("new instruction"))[-1]
    assert isinstance(event, RunCompletedEvent)
    assert event.metrics is not None
    assert event.metrics.elapsed == 7 and event.metrics.retry == 5
    assert event.metrics.model == 2 and event.metrics.rate is None


async def test_cancel_second_approval_keeps_only_completed_call(tmp_path):
    waiting = asyncio.Event()

    async def approve(call):
        assert call.name == "write_file"
        waiting.set()
        await asyncio.Event().wait()

    class Provider(StubProvider):
        async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
            for name, args in (
                ("todo_write", {"todos": [{"id": "one", "content": "Check"}]}),
                ("write_file", {"path": "pending", "content": "never"}),
            ):
                yield ToolCallStartEvent(id=name, name=name)
                yield ToolCallDeltaEvent(id=name, arguments_delta=json.dumps(args))
                yield ToolCallEndEvent(id=name)
            yield MessageEndEvent(finish_reason="tool_use")

    agent = Agent(
        Provider(),
        AgentConfig(model="m"),
        tools=register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path)),
        permission_policy=PermissionPolicy(
            mode="ask", read_only_tools={"todo_write"}, approval_handler=approve
        ),
    )
    state = AgentState()
    store = JsonlSessionStore(tmp_path / "sessions")
    conversation = Conversation(store, tmp_path)
    conversation.prepare(state, "test", "m")

    async def run():
        async for event in agent.run("old instruction", state=state):
            conversation.record(event, state)

    task = asyncio.create_task(run())
    await asyncio.wait_for(waiting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for current in [state, store.resume(state.session_id)]:
        assert current.todos[0].content == "Check"
        current.messages.append(Message.user("continue independently"))
        builder = ContextBuilder.create(AgentConfig(model="m"), None, [])
        messages = builder.request(current).messages
        assert [m.role for m in messages] == ["user", "assistant", "tool", "user"]
        assert (
            "cancelled" in messages[0].text
            and "old instruction" not in messages[0].text
        )
        [call] = messages[1].content
        [result] = messages[2].content
        assert isinstance(call, ToolCallBlock) and call.name == "todo_write"
        assert isinstance(result, ToolResultBlock) and result.tool_call_id == call.id
        assert not (tmp_path / "pending").exists()
