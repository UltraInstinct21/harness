from collections.abc import AsyncIterator
from pathlib import Path
from types import TracebackType
from typing import Self

from harness.agent import Agent, AgentConfig, AgentState, RunCompletedEvent
from harness.permissions import PermissionPolicy
from harness.runtime import LocalRuntime
from harness.tools import (
    ToolRegistry,
    register_builtin_tools,
    truncate_head_tail,
)
from harness.types import (
    MessageEndEvent,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)


def test_truncate_head_tail_with_optional_spill_dir(tmp_path: Path) -> None:
    short = "hello"
    assert truncate_head_tail(short, 20) == "hello"

    long_text = ("H" * 100) + ("M" * 100) + ("T" * 100)
    truncated = truncate_head_tail(long_text, 50, spill_dir=tmp_path, label="test")
    assert truncated.startswith("H" * 30)
    assert truncated.endswith("T" * 20)
    assert "truncated 250 chars" in truncated
    assert "full output saved to" in truncated

    saved_files = list(tmp_path.glob("test-*.txt"))
    assert len(saved_files) == 1
    assert saved_files[0].read_text(encoding="utf-8") == long_text


async def test_read_file_tool_slices_empty_and_errors(tmp_path: Path) -> None:
    (tmp_path / "empty.txt").write_text("", encoding="utf-8")
    (tmp_path / "demo.py").write_text("line1\nline2\nline3\nline4\n", encoding="utf-8")

    reg = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))

    empty_res = await reg.execute(
        ToolCallBlock(id="1", name="read_file", arguments={"path": "empty.txt"})
    )
    assert empty_res.is_error is False
    assert "(empty file)" in empty_res.content

    slice_res = await reg.execute(
        ToolCallBlock(
            id="2",
            name="read_file",
            arguments={"path": "demo.py", "start_line": 2, "end_line": 3},
        )
    )
    assert slice_res.is_error is False
    assert "lines 2-3 of 4" in slice_res.content
    assert "2 | line2" in slice_res.content
    assert "3 | line3" in slice_res.content
    assert "line1" not in slice_res.content

    bad_range = await reg.execute(
        ToolCallBlock(
            id="3",
            name="read_file",
            arguments={"path": "demo.py", "start_line": 4, "end_line": 2},
        )
    )
    assert bad_range.is_error is True
    assert "end_line" in bad_range.content

    past_eof = await reg.execute(
        ToolCallBlock(
            id="4",
            name="read_file",
            arguments={"path": "demo.py", "start_line": 99},
        )
    )
    assert past_eof.is_error is True
    assert "exceeds file length" in past_eof.content


async def test_write_and_edit_file_tools(tmp_path: Path) -> None:
    reg = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))

    write_res = await reg.execute(
        ToolCallBlock(
            id="w1",
            name="write_file",
            arguments={"path": "app/main.py", "content": "x = 1\ny = 1\n"},
        )
    )
    assert write_res.is_error is False
    assert "Wrote 2 lines" in write_res.content

    # Ambiguous edit rejected when replace_all=False
    ambiguous = await reg.execute(
        ToolCallBlock(
            id="e1",
            name="edit_file",
            arguments={"path": "app/main.py", "old_text": "1", "new_text": "2"},
        )
    )
    assert ambiguous.is_error is True
    assert "Ambiguous edit" in ambiguous.content

    # replace_all=True succeeds and returns unified diff
    replaced = await reg.execute(
        ToolCallBlock(
            id="e2",
            name="edit_file",
            arguments={
                "path": "app/main.py",
                "old_text": "1",
                "new_text": "2",
                "replace_all": True,
            },
        )
    )
    assert replaced.is_error is False
    assert "Applied 2 replacement(s)" in replaced.content
    assert "-x = 1" in replaced.content
    assert "+x = 2" in replaced.content
    assert (tmp_path / "app/main.py").read_text(encoding="utf-8") == "x = 2\ny = 2\n"

    # Missing old_text fails cleanly
    missing = await reg.execute(
        ToolCallBlock(
            id="e3",
            name="edit_file",
            arguments={"path": "app/main.py", "old_text": "z = 9", "new_text": "z = 0"},
        )
    )
    assert missing.is_error is True
    assert "not found" in missing.content


async def test_edit_file_preserves_crlf_line_endings(tmp_path: Path) -> None:
    crlf_file = tmp_path / "win.txt"
    crlf_file.write_bytes(b"alpha\r\nbeta\r\ngamma\r\n")

    reg = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))
    res = await reg.execute(
        ToolCallBlock(
            id="e_crlf",
            name="edit_file",
            arguments={
                "path": "win.txt",
                "old_text": "alpha\nbeta",
                "new_text": "alpha\nBETA",
            },
        )
    )
    assert res.is_error is False
    assert crlf_file.read_bytes() == b"alpha\r\nBETA\r\ngamma\r\n"


async def test_shell_tool_formatting_and_timeout(tmp_path: Path) -> None:
    reg = register_builtin_tools(
        ToolRegistry(),
        LocalRuntime(tmp_path),
        max_output_chars=200,
    )

    ok = await reg.execute(
        ToolCallBlock(id="s1", name="shell", arguments={"command": "echo hi"})
    )
    assert ok.is_error is False
    assert "exit_code: 0" in ok.content
    assert "stdout:\nhi" in ok.content

    timed = await reg.execute(
        ToolCallBlock(
            id="s2",
            name="shell",
            arguments={"command": "sleep 5", "timeout": 0.15},
        )
    )
    assert timed.is_error is False
    assert "timed_out: true" in timed.content


class _TwoTurnCodingProvider:
    def __init__(self, turns: list[list[StreamEvent]]) -> None:
        self._turns = list(turns)

    @property
    def name(self) -> str:
        return "fake"

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
        for ev in self._turns.pop(0):
            yield ev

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


async def test_agent_end_to_end_coding_workflow_with_permissions(tmp_path: Path) -> None:
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    provider = _TwoTurnCodingProvider(
        [
            # Turn 1: fix the bug with edit_file
            [
                ToolCallStartEvent(id="c1", name="edit_file"),
                ToolCallDeltaEvent(
                    id="c1",
                    arguments_delta='{"path":"calc.py","old_text":"return a - b","new_text":"return a + b"}',
                ),
                ToolCallEndEvent(id="c1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 2: try shell (denied in headless workspace mode), then finish
            [
                ToolCallStartEvent(id="c2", name="shell"),
                ToolCallDeltaEvent(id="c2", arguments_delta='{"command":"echo hi"}'),
                ToolCallEndEvent(id="c2"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 3: respond after seeing permission denial
            [
                TextDeltaEvent(text="Fixed calc.py; shell was denied."),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )

    tools = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))
    # Headless workspace mode allows edit_file, denies shell without blocking
    policy = PermissionPolicy(mode="workspace", approval_handler=None)
    agent = Agent(
        provider,
        AgentConfig(model="test"),
        tools=tools,
        permission_policy=policy,
    )
    state = AgentState()

    events = [ev async for ev in agent.run("Fix calc.py", state=state)]
    final = events[-1]
    assert isinstance(final, RunCompletedEvent)
    assert final.stop_reason == "completed"
    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == (
        "def add(a, b):\n    return a + b\n"
    )
    assert any(
        "Permission denied" in m.content[0].content
        for m in state.messages
        if m.role == "tool" and hasattr(m.content[0], "content")
    )


async def test_edit_file_atomic_multi_edit_and_rollback(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")

    reg = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))

    # Multi-edit applies all edits atomically in one write
    ok = await reg.execute(
        ToolCallBlock(
            id="me1",
            name="edit_file",
            arguments={
                "path": "code.py",
                "edits": [
                    {"old_text": "a = 1", "new_text": "a = 10"},
                    {"old_text": "c = 3", "new_text": "c = 30"},
                ],
            },
        )
    )
    assert ok.is_error is False
    assert "Applied 2 replacement(s)" in ok.content
    assert target.read_text(encoding="utf-8") == "a = 10\nb = 2\nc = 30\n"

    # If edit #2 fails, edit #1 must NOT be written to disk
    failed = await reg.execute(
        ToolCallBlock(
            id="me2",
            name="edit_file",
            arguments={
                "path": "code.py",
                "edits": [
                    {"old_text": "a = 10", "new_text": "a = 999"},
                    {"old_text": "nonexistent", "new_text": "x"},
                ],
            },
        )
    )
    assert failed.is_error is True
    assert "Edit #2 failed" in failed.content
    assert target.read_text(encoding="utf-8") == "a = 10\nb = 2\nc = 30\n"

    # Mixing edits with old_text/new_text is rejected by schema validation
    mixed = await reg.execute(
        ToolCallBlock(
            id="me3",
            name="edit_file",
            arguments={
                "path": "code.py",
                "old_text": "a = 10",
                "new_text": "a = 1",
                "edits": [{"old_text": "b = 2", "new_text": "b = 20"}],
            },
        )
    )
    assert mixed.is_error is True
    assert "not both" in mixed.content


async def test_fs_tools_via_registry(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "hello.py").write_text("print('hi')\n", encoding="utf-8")

    reg = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))

    listed = await reg.execute(
        ToolCallBlock(id="l1", name="list_dir", arguments={"path": ".", "depth": 2})
    )
    assert listed.is_error is False
    assert "pkg/" in listed.content
    assert "hello.py" in listed.content

    globbed = await reg.execute(
        ToolCallBlock(id="g1", name="glob", arguments={"pattern": "**/*.py"})
    )
    assert globbed.is_error is False
    assert "pkg/hello.py" in globbed.content

    grepped = await reg.execute(
        ToolCallBlock(id="r1", name="grep", arguments={"pattern": "print"})
    )
    assert grepped.is_error is False
    assert "pkg/hello.py:1:print('hi')" in grepped.content

    moved = await reg.execute(
        ToolCallBlock(
            id="m1",
            name="move_file",
            arguments={"source": "pkg/hello.py", "destination": "pkg/greet.py"},
        )
    )
    assert moved.is_error is False
    assert (tmp_path / "pkg" / "greet.py").exists()

    deleted = await reg.execute(
        ToolCallBlock(id="d1", name="delete_file", arguments={"path": "pkg/greet.py"})
    )
    assert deleted.is_error is False
    assert not (tmp_path / "pkg" / "greet.py").exists()
