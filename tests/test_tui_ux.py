"""Tests for TUI clipboard/selection, interactive scrollbar, and modal picker dialogs."""

from __future__ import annotations

import base64
from pathlib import Path

from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType

from harness.cli.tui_clipboard import (
    build_osc52_sequence,
    extract_selection_text,
    highlight_line_selection,
)
from harness.cli.tui_dialogs import (
    NEW_SESSION_SENTINEL,
    PickerDialog,
    build_custom_model_option,
    build_model_picker_options,
    build_session_picker_options,
)
from harness.cli.tui_scrollbar import InteractiveScrollbarControl, compute_thumb
from harness.session import JsonlSessionStore, MessageEntry, Metadata
from harness.types import Message


def test_selection_extract_and_highlight_multiline() -> None:
    lines = [
        [("class:text", "hello world")],
        [("class:text", "second line")],
        [("class:text", "third line")],
    ]
    assert extract_selection_text(lines, (0, 6), (0, 10)) == "world"
    # Reversed drag direction (bottom-up) produces identical result.
    assert extract_selection_text(lines, (2, 4), (0, 6)) == "world\nsecond line\nthird"

    highlighted = highlight_line_selection(lines[0], 0, (0, 6), (0, 10))
    assert highlighted == [("class:text", "hello "), ("class:selection", "world")]
    # Unselected rows are returned untouched.
    assert highlight_line_selection(lines[2], 2, (0, 0), (1, 3)) is lines[2]


def test_osc52_sequence_encoding_and_tmux_wrapping() -> None:
    plain = build_osc52_sequence("hello", in_tmux=False)
    expected = base64.b64encode(b"hello").decode("ascii")
    assert plain == f"\x1b]52;c;{expected}\x07"

    tmux = build_osc52_sequence("hello", in_tmux=True)
    assert tmux.startswith("\x1bPtmux;\x1b\x1b]52;c;")
    assert tmux.endswith("\x07\x1b\\")


def test_compute_thumb_bounds_and_fitting_content() -> None:
    assert compute_thumb(10, 20, 0) is None
    assert compute_thumb(20, 20, 0) is None

    top_start = compute_thumb(100, 20, 0)
    assert top_start == (0, 4)

    top_end = compute_thumb(100, 20, 80)
    assert top_end == (16, 4)
    # Half-open thumb ends right at viewport bottom (no off-by-one overflow).
    assert top_end[0] + top_end[1] == 20


def test_interactive_scrollbar_click_drag_and_wheel() -> None:
    state = {"offset": 0}
    scroll_deltas: list[int] = []

    control = InteractiveScrollbarControl(
        get_metrics=lambda: (100, 20, state["offset"]),
        on_scroll_to=lambda offset: state.__setitem__("offset", offset),
        on_scroll_by=lambda delta: scroll_deltas.append(delta),
    )

    content = control.create_content(1, 20)
    assert content.line_count == 20
    assert content.get_line(0) == [("class:scrollbar.thumb", "┃")]
    assert content.get_line(19) == [("class:scrollbar.track", "│")]

    # Clicking near bottom jumps scroll offset down.
    control.mouse_handler(
        MouseEvent(
            position=Point(x=0, y=18),
            event_type=MouseEventType.MOUSE_DOWN,
            button=MouseButton.LEFT,
            modifiers=frozenset(),
        )
    )
    assert state["offset"] > 60

    # Dragging back to top scrubs back to 0.
    control.mouse_handler(
        MouseEvent(
            position=Point(x=0, y=0),
            event_type=MouseEventType.MOUSE_MOVE,
            button=MouseButton.LEFT,
            modifiers=frozenset(),
        )
    )
    assert state["offset"] == 0

    control.mouse_handler(
        MouseEvent(
            position=Point(x=0, y=0),
            event_type=MouseEventType.MOUSE_UP,
            button=MouseButton.LEFT,
            modifiers=frozenset(),
        )
    )

    # Mouse wheel on scrollbar still scrolls transcript.
    control.mouse_handler(
        MouseEvent(
            position=Point(x=0, y=5),
            event_type=MouseEventType.SCROLL_DOWN,
            button=MouseButton.NONE,
            modifiers=frozenset(),
        )
    )
    assert scroll_deltas == [3]


def test_model_picker_filters_groups_and_custom_entry() -> None:
    options = build_model_picker_options(
        current_provider="openrouter",
        current_model="anthropic/claude-sonnet-4",
        available_providers={"openrouter", "openai"},
        recent_models=["anthropic/claude-sonnet-4"],
    )
    chosen: list[object] = []
    dialog = PickerDialog(
        title="Models",
        options=options,
        on_select=chosen.append,
        on_cancel=lambda: None,
        on_invalidate=lambda: None,
        custom_option_builder=lambda q: build_custom_model_option(
            q,
            current_provider="openrouter",
            available_providers={"openrouter", "openai"},
        ),
    )

    # Initial selection lands on the active model.
    assert dialog.selected_option is not None
    assert dialog.selected_option.value == ("openrouter", "anthropic/claude-sonnet-4")

    # Filtering to an OpenAI model selects it and skips disabled providers.
    dialog.filter_buffer.text = "o3-mini"
    assert dialog.selected_option is not None
    assert dialog.selected_option.value == ("openai", "o3-mini")
    assert dialog.confirm() is True
    assert chosen == [("openai", "o3-mini")]

    # Typing a brand-new custom provider/model offers a selectable custom option.
    dialog.filter_buffer.text = "openai/o4-mini-custom"
    assert dialog.selected_option is not None
    assert dialog.selected_option.value == ("openai", "o4-mini-custom")


def test_session_picker_lists_workspace_sessions_and_new_action(tmp_path: Path) -> None:
    store = JsonlSessionStore.for_workspace(tmp_path)
    tree = store.create(
        Metadata(
            workspace=str(tmp_path),
            provider="openrouter",
            model="anthropic/claude-sonnet-4",
        )
    )
    store.append(
        tree.root.id,
        MessageEntry(parent_id=tree.active, data=Message.user("Fix the scrollbar bug")),
    )

    options = build_session_picker_options(store, active_session_id=tree.root.id)
    assert options[0].value == NEW_SESSION_SENTINEL
    assert len(options) == 2
    assert options[1].value == tree.root.id
    assert options[1].active is True
    assert "Fix the scrollbar bug" in options[1].label


def test_tui_model_and_session_modals_tok_per_sec_copy_and_tool_click(
    tmp_path: Path, monkeypatch: object
) -> None:
    from collections.abc import AsyncGenerator
    from types import TracebackType
    from typing import Self

    from prompt_toolkit.formatted_text.utils import fragment_list_to_text

    from harness.agent import (
        AgentTextDeltaEvent,
        MessageCompletedEvent,
        RunCompletedEvent,
        ToolExecutionCompletedEvent,
        ToolExecutionStartedEvent,
        TurnStartedEvent,
        UsageUpdatedEvent,
    )
    from harness.cli.sessions import Conversation
    from harness.cli.tui import HarnessTUI
    from harness.cli.tui_state import ThroughputTracker, format_tok_per_sec
    from harness.runtime import LocalRuntime
    from harness.tools import ToolRegistry
    from harness.types import (
        ModelRequest,
        StreamEvent,
        ToolCallBlock,
        ToolResultBlock,
        Usage,
    )

    class _DummyProvider:
        def __init__(self, provider_name: str = "openrouter") -> None:
            self._name = provider_name

        @property
        def name(self) -> str:
            return self._name

        async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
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

    # 1. Throughput tracker unit check (live estimate + exact usage)
    tracker = ThroughputTracker()
    assert format_tok_per_sec(tracker.current_rate()) == "-- tok/s"
    tracker.on_turn_start()
    tracker.on_text_delta("a" * 40, now=10.0)
    tracker.on_text_delta("b" * 40, now=11.0)
    live = tracker.current_rate(now=11.0)
    assert live is not None and live > 0
    tracker.on_usage(50, now=11.0)
    tracker.on_turn_end(now=11.0)
    assert tracker.current_rate() == 50.0
    assert format_tok_per_sec(tracker.current_rate()) == "50.0 tok/s"

    # 2. Full TUI integration: modals, tok/s (no turns), drag copy, click tool details
    store = JsonlSessionStore.for_workspace(tmp_path)
    saved_tree = store.create(
        Metadata(
            workspace=str(tmp_path),
            provider="openai",
            model="gpt-4o",
        )
    )
    store.append(
        saved_tree.root.id,
        MessageEntry(parent_id=saved_tree.active, data=Message.user("saved prompt")),
    )

    copied_payloads: list[str] = []
    monkeypatch.setattr(  # type: ignore[attr-defined]
        "harness.cli.tui.copy_to_clipboard",
        lambda text, output=None: copied_payloads.append(text) or True,
    )

    tui = HarnessTUI(
        provider=_DummyProvider("openrouter"),
        provider_name="openrouter",
        model_id="anthropic/claude-sonnet-4",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="workspace",
        conversation=Conversation(store, tmp_path),
        provider_factories={"openai": lambda: _DummyProvider("openai")},
    )
    try:
        # Status bar shows tok/s and does NOT show turns
        status_idle = fragment_list_to_text(tui._get_status_text())
        assert "tok/s" in status_idle
        assert "turns" not in status_idle

        # Bare /model opens model/provider modal and switches both provider & model
        tui._input_buffer.text = "/model"
        tui._submit_input()
        assert tui._active_dialog is not None
        tui._active_dialog.filter_buffer.text = "o3-mini"
        assert tui._active_dialog.confirm() is True
        assert tui._active_dialog is None
        assert tui._ctx.provider_name == "openai"
        assert tui._ctx.model_id == "o3-mini"

        # OpenCode leader state shows leader hints in status bar
        tui._enter_leader()
        assert "[Ctrl+X]" in fragment_list_to_text(tui._get_status_text())
        tui._cancel_leader()

        # Tool execution with arguments + short output is still click-expandable
        call = ToolCallBlock(
            id="tc1", name="read_file", arguments={"path": "README.md"}
        )
        tui._handle_event(ToolExecutionStartedEvent(run_id="r", turn=1, tool_call=call))
        tui._handle_event(
            ToolExecutionCompletedEvent(
                run_id="r",
                turn=1,
                tool_name="read_file",
                result=ToolResultBlock(
                    tool_call_id="tc1", content="short file body", is_error=False
                ),
            )
        )
        assert tui._transcript.collapsible_tool_counts() == (1, 1)
        lines = tui._transcript.text.splitlines()
        tool_row = next(i for i, ln in enumerate(lines) if "✓ read_file" in ln)
        assert "args:" not in tui._transcript.text

        # Single click expands tool details (showing args & body)
        tui._transcript.mouse_handler(
            MouseEvent(
                position=Point(x=2, y=tool_row),
                event_type=MouseEventType.MOUSE_DOWN,
                button=MouseButton.LEFT,
                modifiers=frozenset(),
            )
        )
        tui._transcript.mouse_handler(
            MouseEvent(
                position=Point(x=2, y=tool_row),
                event_type=MouseEventType.MOUSE_UP,
                button=MouseButton.LEFT,
                modifiers=frozenset(),
            )
        )
        assert "args:" in tui._transcript.text
        assert "short file body" in tui._transcript.text

        # Drag-selection copies text without toggling the tool block
        tui._transcript.mouse_handler(
            MouseEvent(
                position=Point(x=0, y=tool_row),
                event_type=MouseEventType.MOUSE_DOWN,
                button=MouseButton.LEFT,
                modifiers=frozenset(),
            )
        )
        tui._transcript.mouse_handler(
            MouseEvent(
                position=Point(x=12, y=tool_row),
                event_type=MouseEventType.MOUSE_MOVE,
                button=MouseButton.LEFT,
                modifiers=frozenset(),
            )
        )
        tui._transcript.mouse_handler(
            MouseEvent(
                position=Point(x=12, y=tool_row),
                event_type=MouseEventType.MOUSE_UP,
                button=MouseButton.LEFT,
                modifiers=frozenset(),
            )
        )
        assert copied_payloads and "read_file" in copied_payloads[-1]
        assert "args:" in tui._transcript.text  # remained expanded

        # Streaming + usage + RunCompletedEvent displays tok/s and no turns
        tui._handle_event(TurnStartedEvent(run_id="r", turn=1))
        tui._handle_event(
            AgentTextDeltaEvent(run_id="r", turn=1, text="Hello world answer")
        )
        tui._handle_event(
            UsageUpdatedEvent(
                run_id="r",
                turn=1,
                turn_usage=Usage(
                    prompt_tokens=10, completion_tokens=20, total_tokens=30
                ),
                total_usage=Usage(
                    prompt_tokens=10, completion_tokens=20, total_tokens=30
                ),
            )
        )
        tui._handle_event(
            MessageCompletedEvent(
                run_id="r",
                turn=1,
                message=Message.assistant("Hello world answer"),
                finish_reason="stop",
            )
        )
        tui._handle_event(
            RunCompletedEvent(
                run_id="r",
                turns=1,
                stop_reason="completed",
                total_usage=Usage(
                    prompt_tokens=10, completion_tokens=20, total_tokens=30
                ),
            )
        )
        assert "tok/s" in tui._transcript.text
        assert "turn(s)" not in tui._transcript.text

        # /sessions dialog lists saved session and resumes on confirm
        tui._open_session_dialog(prefer_latest=True)
        assert tui._active_dialog is not None
        assert tui._active_dialog.confirm() is True
        assert tui._ctx.state.session_id == saved_tree.root.id
        assert "saved prompt" in tui._transcript.text

        # /mouse toggles mouse capture for native terminal selection
        assert tui._mouse_enabled is True
        tui._input_buffer.text = "/mouse"
        tui._submit_input()
        assert tui._mouse_enabled is False
    finally:
        tui.close()
