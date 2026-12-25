"""Tests for TUI incremental rendering, resize reflow, memory cap, and UX improvements."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncGenerator
from pathlib import Path
from types import TracebackType
from typing import Self

from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text.utils import fragment_list_to_text
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen, WritePosition

from harness.agent import (
    Agent,
    AgentConfig,
    AgentState,
    AgentTextDeltaEvent,
    ContextCompactedEvent,
    MessageCompletedEvent,
    RetryScheduledEvent,
    RunCompletedEvent,
    RunStartedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
    TurnStartedEvent,
)
from harness.cli.tui import HarnessTUI
from harness.cli.tui_markdown import LIST_CHUNK_ITEMS, IncrementalMarkdownStream
from harness.cli.tui_state import ActivityState, format_elapsed
from harness.cli.tui_transcript import SYNC_REFLOW_BLOCK_LIMIT
from harness.provider import RateLimitError
from harness.runtime import LocalRuntime
from harness.tools import ToolRegistry
from harness.types import (
    Message,
    MessageEndEvent,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolResultBlock,
)


class _ScriptedProvider:
    def __init__(self, turns: list[list[StreamEvent] | Exception]) -> None:
        self._turns = list(turns)
        self.requests: list[ModelRequest] = []

    @property
    def name(self) -> str:
        return "scripted"

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        self.requests.append(request)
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


def _make_tui(
    tmp_path: Path,
    *,
    provider: _ScriptedProvider | None = None,
    state: AgentState | None = None,
    context_window: int | None = 4000,
    max_transcript_lines: int = 10_000,
    max_transcript_blocks: int = 2_000,
) -> HarnessTUI:
    return HarnessTUI(
        provider=provider or _ScriptedProvider([]),
        provider_name="openrouter",
        model_id="test-model",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="workspace",
        state=state,
        context_window=context_window,
        max_transcript_lines=max_transcript_lines,
        max_transcript_blocks=max_transcript_blocks,
    )


def _render_transcript_window(
    tui: HarnessTUI, *, width: int = 80, height: int = 20
) -> Screen:
    screen = Screen(default_char=None)
    tui._transcript_window.write_to_screen(
        screen=screen,
        mouse_handlers=MouseHandlers(),
        write_position=WritePosition(xpos=0, ypos=0, width=width, height=height),
        parent_style="",
        erase_bg=False,
        z_index=None,
    )
    return screen


def test_incremental_markdown_buffers_chunks_and_freezes_blocks() -> None:
    stream = IncrementalMarkdownStream()
    stream.append("First paragraph.\n\n")
    # Chunks are buffered without eagerly concatenating into _tail
    assert len(stream._pending_chunks) == 1
    assert stream._tail == ""

    stream.append("Second paragraph")
    frozen, tail = stream.advance()
    assert len(frozen) == 1
    assert frozen[0].markdown == "First paragraph."
    assert tail is not None and tail.markdown == "Second paragraph"

    # Tight list freezes in chunks of LIST_CHUNK_ITEMS without dropping items
    stream.reset()
    for i in range(LIST_CHUNK_ITEMS + 3):
        stream.append(f"- item {i}\n")
    frozen, tail = stream.advance()
    assert len(frozen) == 1
    assert frozen[0].kind == "block"
    assert f"item {LIST_CHUNK_ITEMS - 1}" in frozen[0].markdown
    assert tail is not None and tail.kind == "list_continuation"
    assert f"item {LIST_CHUNK_ITEMS}" in tail.markdown


def test_incremental_markdown_preserves_fenced_code_and_indented_continuations() -> (
    None
):
    stream = IncrementalMarkdownStream()
    # Blank line inside a fenced code block must NOT split the block
    stream.append("```python\nx = 1\n\ny = 2\n")
    frozen, tail = stream.advance()
    assert frozen == []
    assert tail is not None and "y = 2" in tail.markdown

    # Closing the fence freezes the whole code block
    stream.append("```\n")
    frozen, tail = stream.advance()
    assert len(frozen) == 1
    assert "x = 1" in frozen[0].markdown and "y = 2" in frozen[0].markdown
    assert tail is None

    # Indented continuation after a blank line stays attached to the list item
    stream.reset()
    stream.append("- item one\n\n  continuation paragraph\n")
    frozen, tail = stream.advance()
    assert frozen == []
    assert tail is not None and "continuation paragraph" in tail.markdown


async def test_streaming_preview_renders_in_background_thread(
    tmp_path: Path, monkeypatch: object
) -> None:
    tui = _make_tui(tmp_path)
    main_thread_id = threading.get_ident()
    worker_threads: list[int] = []

    import harness.cli.tui as tui_mod

    original_worker = tui_mod._render_segments_worker

    def spy_worker(*args, **kwargs):
        worker_threads.append(threading.get_ident())
        return original_worker(*args, **kwargs)

    monkeypatch.setattr(tui_mod, "_render_segments_worker", spy_worker)  # type: ignore[attr-defined]
    try:
        # First delta renders on leading edge; second delta schedules off-loop worker
        tui._handle_event(AgentTextDeltaEvent(run_id="r", turn=1, text="hello"))
        tui._handle_event(AgentTextDeltaEvent(run_id="r", turn=1, text=" background"))
        async with asyncio.timeout(2):
            while tui._has_pending_render:
                await asyncio.sleep(0.01)
        assert "hello background" in tui._transcript.text
        assert any(tid != main_thread_id for tid in worker_threads)
    finally:
        tui.close()


def test_transcript_reflows_on_terminal_resize(tmp_path: Path) -> None:
    tui = _make_tui(tmp_path)
    try:
        paragraph = " ".join(["longword"] * 25)
        tui._handle_event(
            MessageCompletedEvent(
                run_id="r",
                turn=1,
                message=Message.assistant(paragraph),
                finish_reason="stop",
            )
        )
        _render_transcript_window(tui, width=100, height=20)
        wide_lines = len(tui._transcript.lines)
        assert tui._transcript.rendered_width == 100

        _render_transcript_window(tui, width=48, height=20)
        narrow_lines = len(tui._transcript.lines)
        assert tui._transcript.rendered_width == 48
        assert narrow_lines > wide_lines
        assert tui._transcript.text.count("longword") == 25
    finally:
        tui.close()


async def test_large_transcript_reflows_asynchronously_on_resize(
    tmp_path: Path,
) -> None:
    tui = _make_tui(tmp_path)
    try:
        for i in range(SYNC_REFLOW_BLOCK_LIMIT + 10):
            tui._append_info(f"entry {i} " + ("word " * 14))
        _render_transcript_window(tui, width=100, height=20)
        async with asyncio.timeout(2):
            while tui._reflow_timer is not None or tui._reflow_task is not None:
                await asyncio.sleep(0.01)
        wide_count = len(tui._transcript.lines)

        _render_transcript_window(tui, width=48, height=20)
        async with asyncio.timeout(2):
            while tui._reflow_timer is not None or tui._reflow_task is not None:
                await asyncio.sleep(0.01)
        assert tui._transcript.rendered_width == 48
        assert len(tui._transcript.lines) > wide_count
    finally:
        tui.close()


def test_transcript_enforces_memory_cap_and_adjusts_scroll(tmp_path: Path) -> None:
    tui = _make_tui(tmp_path, max_transcript_lines=120, max_transcript_blocks=40)
    try:
        for i in range(80):
            tui._append_info(f"row-{i}\nline-b-{i}\nline-c-{i}")

        assert tui._transcript.block_count <= 40
        assert len(tui._transcript.lines) <= 125
        assert tui._transcript.trimmed_blocks > 0
        assert "earlier transcript trimmed" in tui._transcript.text
        assert "row-79" in tui._transcript.text
        assert "row-0" not in tui._transcript.text

        # When scrolled up, further evictions keep scroll offset anchored non-negative
        tui._scroll_by(-30)
        before_offset = tui._scroll_offset
        assert tui._auto_scroll is False
        for i in range(10):
            tui._append_info(f"extra-{i}\nb\nc")
        assert 0 <= tui._scroll_offset <= before_offset
    finally:
        tui.close()


async def test_approval_preserves_draft_input_and_pauses_spinner(
    tmp_path: Path,
) -> None:
    tui = _make_tui(tmp_path)
    try:
        # Simulate user typing a draft with cursor in the middle while busy
        tui._input_buffer.set_document(
            Document("follow up question", cursor_position=9)
        )
        tui._turn_task = asyncio.create_task(asyncio.sleep(10))
        tui._start_spinner()
        assert tui._spinner_timer is not None

        approval_task = asyncio.create_task(
            tui._request_approval(
                ToolCallBlock(id="c1", name="shell", arguments={"command": "ls"})
            )
        )
        await asyncio.sleep(0)

        # While approval is active: buffer cleared for y/s/n, spinner paused, status shows approval
        assert tui._input_buffer.text == ""
        assert tui._spinner_timer is None
        assert "awaiting approval" in fragment_list_to_text(tui._get_status_text())

        tui._input_buffer.text = "y"
        tui._submit_input()
        outcome = await approval_task

        assert outcome == "allow_once"
        assert tui._input_buffer.text == "follow up question"
        assert tui._input_buffer.cursor_position == 9
        assert tui._spinner_timer is not None

        tui._turn_task.cancel()
        try:
            await tui._turn_task
        except asyncio.CancelledError:
            pass
    finally:
        tui.close()


def test_activity_states_elapsed_time_and_context_usage(tmp_path: Path) -> None:
    assert format_elapsed(0.0) == "0.0s"
    assert format_elapsed(2.44) == "2.4s"
    assert format_elapsed(14.9) == "14s"
    assert format_elapsed(65.0) == "1m 05s"

    activity = ActivityState()
    activity.start("thinking")
    assert "thinking…" in activity.label(
        is_busy=True, now=(activity.started_at or 0) + 1.5
    )
    assert "1.5s" in activity.label(is_busy=True, now=(activity.started_at or 0) + 1.5)

    activity.on_event(
        RetryScheduledEvent(
            run_id="r", turn=1, attempt=2, delay_seconds=1.5, error="429"
        )
    )
    assert "retrying (attempt 2 · 1.5s)…" in activity.label(is_busy=True)

    activity.on_event(
        ToolExecutionStartedEvent(
            run_id="r",
            turn=1,
            tool_call=ToolCallBlock(id="c1", name="read_file", arguments={}),
        )
    )
    assert "running read_file…" in activity.label(is_busy=True)

    activity.on_event(AgentTextDeltaEvent(run_id="r", turn=1, text="hi"))
    assert "streaming…" in activity.label(is_busy=True)

    activity.on_event(
        ContextCompactedEvent(run_id="r", compacted_count=4, total_messages=8)
    )
    assert "compacting…" in activity.label(is_busy=True)

    # Context percentage appears in status bar
    state = AgentState(messages=[Message.user("hello " * 200)])
    tui = _make_tui(tmp_path, state=state, context_window=2000)
    try:
        status_text = fragment_list_to_text(tui._get_status_text())
        assert "ctx " in status_text and "%" in status_text
    finally:
        tui.close()


async def test_agent_emits_retry_and_compaction_events() -> None:
    # RetryScheduledEvent emitted before retrying a retryable error
    provider = _ScriptedProvider(
        [
            RateLimitError("rate limited", retry_after=0.0),
            [TextDeltaEvent(text="ok"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent = Agent(
        provider,
        AgentConfig(model="m", max_provider_retries=1, retry_base_delay=0.0),
    )
    events = [ev async for ev in agent.run("hi")]
    retries = [ev for ev in events if isinstance(ev, RetryScheduledEvent)]
    assert len(retries) == 1
    assert retries[0].attempt == 1
    assert retries[0].delay_seconds == 0.0

    # ContextCompactedEvent emitted when ContextBuilder auto-compacts
    provider2 = _ScriptedProvider(
        [[TextDeltaEvent(text="done"), MessageEndEvent(finish_reason="stop")]]
    )
    long_state = AgentState(
        messages=[
            Message.user("constraint " + "a" * 600),
            Message.assistant("decision " + "b" * 600),
            Message.user("task " + "c" * 600),
            Message.assistant("reply " + "d" * 600),
        ]
    )
    agent2 = Agent(provider2, AgentConfig(model="m", context_window=750))
    events2 = [ev async for ev in agent2.run("continue", state=long_state)]
    compactions = [ev for ev in events2 if isinstance(ev, ContextCompactedEvent)]
    assert len(compactions) == 1
    assert compactions[0].compacted_count > 0


def test_scroll_indicator_and_jump_shortcuts(tmp_path: Path) -> None:
    tui = _make_tui(tmp_path)
    try:
        long_reply = "\n".join(f"- item-{i}" for i in range(60))
        tui._handle_event(
            MessageCompletedEvent(
                run_id="r",
                turn=1,
                message=Message.assistant(long_reply),
                finish_reason="stop",
            )
        )
        _render_transcript_window(tui, width=80, height=15)
        tui._scroll_by(-18)
        status = fragment_list_to_text(tui._get_status_text())
        assert "↓18" in status
        assert "Ctrl+G" in status

        tui._jump_to_bottom()
        assert tui._auto_scroll is True
        assert "[scrolled" not in fragment_list_to_text(tui._get_status_text())

        tui._jump_to_top()
        assert tui._auto_scroll is False
        assert tui._scroll_offset == 0
    finally:
        tui.close()


def test_collapsible_tool_outputs_toggle_latest_all_and_by_line(
    tmp_path: Path,
) -> None:
    tui = _make_tui(tmp_path)
    try:
        long_output = "\n".join(f"output line {i}" for i in range(25))
        tui._handle_event(
            ToolExecutionCompletedEvent(
                run_id="r",
                turn=1,
                tool_name="read_file",
                result=ToolResultBlock(
                    tool_call_id="c1", content=long_output, is_error=False
                ),
            )
        )
        diff_output = (
            "Edited foo.py\n--- a/foo.py\n+++ b/foo.py\n@@ -1,2 +1,2 @@\n"
            "-old_val = 1\n+new_val = 2\n"
        )
        tui._handle_event(
            ToolExecutionCompletedEvent(
                run_id="r",
                turn=1,
                tool_name="edit_file",
                result=ToolResultBlock(
                    tool_call_id="c2", content=diff_output, is_error=False
                ),
            )
        )

        # Both start collapsed by default
        assert tui._transcript.collapsible_tool_counts() == (2, 2)
        assert "Ctrl+O expand" in tui._transcript.text
        assert "output line 20" not in tui._transcript.text
        assert "new_val = 2" not in tui._transcript.text

        # Toggle latest (edit_file) expands only the diff
        tui._toggle_latest_tool()
        assert tui._transcript.collapsible_tool_counts() == (1, 2)
        assert "new_val = 2" in tui._transcript.text
        assert "output line 20" not in tui._transcript.text

        # Toggle all expands the remaining collapsed tool too
        tui._toggle_all_tools()
        assert tui._transcript.collapsible_tool_counts() == (0, 2)
        assert "output line 20" in tui._transcript.text
        assert "new_val = 2" in tui._transcript.text

        # Toggle all again collapses both
        tui._toggle_all_tools()
        assert tui._transcript.collapsible_tool_counts() == (2, 2)
        assert "output line 20" not in tui._transcript.text

        # Clicking the line of the first tool block toggles it directly
        lines = tui._transcript.text.splitlines()
        read_line = next(i for i, ln in enumerate(lines) if "read_file" in ln)
        assert tui._transcript.toggle_tool_at_line(read_line) is True
        assert "output line 20" in tui._transcript.text
    finally:
        tui.close()


def test_turn_lifecycle_updates_status_through_events(tmp_path: Path) -> None:
    tui = _make_tui(tmp_path)
    try:
        tui._handle_event(RunStartedEvent(run_id="r", session_id="s", model="m"))
        tui._handle_event(TurnStartedEvent(run_id="r", turn=1))
        assert "thinking…" in fragment_list_to_text(tui._get_status_text())

        tui._handle_event(AgentTextDeltaEvent(run_id="r", turn=1, text="hello"))
        assert "streaming…" in fragment_list_to_text(tui._get_status_text())

        tui._handle_event(
            RunCompletedEvent(run_id="r", turns=1, stop_reason="completed")
        )
        assert "idle" in fragment_list_to_text(tui._get_status_text())
    finally:
        tui.close()
