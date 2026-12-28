"""UI state models for HarnessTUI: activity status, elapsed timing, scroll, drafts, and chrome formatting."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.utils import get_cwidth
from rich.cells import set_cell_size

from rath_cli.agent import (
    AgentEvent,
    AgentTextDeltaEvent,
    ContextCompactedEvent,
    MessageCompletedEvent,
    RetryScheduledEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    RunStartedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
    TurnStartedEvent,
)
from rath_cli.agent.events import RunMetrics
from rath_cli.cli.theme import sanitize_terminal_text
from rath_cli.context import ContextUsage
from rath_cli.tools.workflow import TodoItem

ActivityPhase = Literal[
    "idle",
    "thinking",
    "streaming",
    "tool",
    "retrying",
    "compacting",
    "approval",
    "question",
]

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def format_elapsed(seconds: float) -> str:
    """Format a monotonic duration compactly for the status bar."""
    clamped = max(0.0, seconds)
    if clamped < 10.0:
        return f"{clamped:.1f}s"
    whole = int(clamped)
    if whole < 60:
        return f"{whole}s"
    minutes, rem = divmod(whole, 60)
    return f"{minutes}m {rem:02d}s"


def format_tok_per_sec(rate: float | None) -> str:
    """Format output throughput in tokens per second."""
    if rate is None:
        return "-- tok/s"
    if rate >= 100.0:
        return f"{rate:.0f} tok/s"
    return f"{rate:.1f} tok/s"


def timing_summary(metrics: RunMetrics, *, detailed: bool = False) -> str:
    usage = metrics.usage
    parts = [f"{metrics.elapsed:.1f}s elapsed"]
    if metrics.complete:
        if usage.prompt_tokens is not None:
            parts.append(f"{usage.prompt_tokens:,} in")
        if usage.completion_tokens is not None:
            parts.append(f"{usage.completion_tokens:,} out")
        if metrics.rate is not None:
            parts.append(format_tok_per_sec(metrics.rate) + " model avg")
    else:
        parts.append("usage incomplete")
    summary = " · ".join(parts)
    if detailed:
        for name, value in [
            ("Model requests", metrics.model),
            ("First provider event", metrics.first_activity),
            ("First text", metrics.first_text),
            ("First tool", metrics.first_tool),
            ("Tool execution", metrics.tools),
            ("Approval", metrics.approval),
            ("User questions", metrics.question),
            ("Retries and backoff", metrics.retry),
        ]:
            if value is not None:
                summary += f"\n{name:<22} {value:.3f}s"
        if usage.reasoning_tokens is not None:
            summary += f"\nReasoning output       {usage.reasoning_tokens:,} tokens"
        if usage.cached_tokens is not None:
            summary += f"\nCached input           {usage.cached_tokens:,} tokens"
    return summary


def checklist(todos: list[TodoItem], width: int, rows: int) -> StyleAndTextTuples:
    if not todos or rows < 9:
        return []
    limit = min(5, max(1, rows // 5 - 1))
    done = sum(t.status == "completed" for t in todos)
    active = next(
        (i for i, t in enumerate(todos) if t.status == "in_progress"),
        next((i for i, t in enumerate(todos) if t.status == "pending"), len(todos) - 1),
    )
    start = max(0, min(active - int(limit > 1), len(todos) - limit))
    extra = len(todos) - limit
    hint = f" · {extra} more" if extra > 0 else ""
    lines: StyleAndTextTuples = [
        ("class:header.accent", f" Tasks {done}/{len(todos)}{hint} · Ctrl+T all")
    ]
    for item in todos[start : start + limit]:
        marker, style = {
            "completed": ("[x]", "status"),
            "pending": ("[ ]", "header"),
            "cancelled": ("[-]", "status"),
            "in_progress": ("[~]", "header.accent"),
        }[item.status]
        label = " ".join(sanitize_terminal_text(item.content).split())
        available = max(1, width - 7)
        if get_cwidth(label) > available:
            label = set_cell_size(label, available - 1) + "…"
        lines.append(("class:" + style, f"\n  {marker} {label}"))
    return lines


@dataclass(frozen=True, slots=True)
class DraftSnapshot:
    """Saved input bar text and cursor position while an approval prompt is active."""

    text: str
    cursor_position: int


@dataclass
class ActivityState:
    """Tracks the current turn phase, active tool/retry detail, spinner frame, and elapsed clock."""

    phase: ActivityPhase = "idle"
    detail: str = ""
    started_at: float | None = None
    spinner_frame: int = 0
    _paused_phase: ActivityPhase | None = None
    _paused_detail: str = ""

    def start(self, phase: ActivityPhase = "thinking", detail: str = "") -> None:
        self.phase = phase
        self.detail = detail
        self.started_at = time.monotonic()
        self.spinner_frame = 0
        self._paused_phase = None
        self._paused_detail = ""

    def reset(self) -> None:
        self.phase = "idle"
        self.detail = ""
        self.started_at = None
        self._paused_phase = None
        self._paused_detail = ""

    def advance_spinner(self) -> None:
        self.spinner_frame = (self.spinner_frame + 1) % len(SPINNER_FRAMES)

    def enter_approval(self) -> None:
        if self.phase != "approval":
            self._paused_phase = self.phase
            self._paused_detail = self.detail
            self.phase = "approval"
            self.detail = ""

    def exit_approval(self) -> None:
        if self.phase == "approval":
            self.phase = self._paused_phase or "idle"
            self.detail = self._paused_detail
            self._paused_phase = None
            self._paused_detail = ""

    def enter_question(self) -> None:
        if self.phase != "question":
            self._paused_phase = self.phase
            self._paused_detail = self.detail
            self.phase = "question"
            self.detail = ""

    def exit_question(self) -> None:
        if self.phase == "question":
            self.phase = self._paused_phase or "idle"
            self.detail = self._paused_detail
            self._paused_phase = None
            self._paused_detail = ""

    def elapsed_seconds(self, now: float | None = None) -> float | None:
        if self.started_at is None:
            return None
        current = time.monotonic() if now is None else now
        return max(0.0, current - self.started_at)

    def on_event(self, event: AgentEvent) -> None:
        if self.phase in ("approval", "question"):
            return
        match event:
            case RunStartedEvent() | TurnStartedEvent():
                if self.started_at is None:
                    self.started_at = time.monotonic()
                self.phase = "thinking"
                self.detail = ""
            case ContextCompactedEvent():
                self.phase = "compacting"
                self.detail = ""
            case RetryScheduledEvent(attempt=attempt, delay_seconds=delay):
                self.phase = "retrying"
                self.detail = f"attempt {attempt} · {delay:g}s"
            case AgentTextDeltaEvent():
                self.phase = "streaming"
                self.detail = ""
            case ToolExecutionStartedEvent(tool_call=call):
                self.phase = "tool"
                self.detail = call.name
            case ToolExecutionCompletedEvent() | MessageCompletedEvent():
                self.phase = "thinking"
                self.detail = ""
            case RunCompletedEvent() | RunCancelledEvent() | RunFailedEvent():
                self.reset()

    def label(self, *, is_busy: bool, now: float | None = None) -> str:
        if self.phase == "approval":
            return "awaiting approval"
        if self.phase == "question":
            return "awaiting answer"
        if not is_busy and self.phase == "idle":
            return "idle"

        spin = SPINNER_FRAMES[self.spinner_frame]
        elapsed = self.elapsed_seconds(now)
        elapsed_part = f" {format_elapsed(elapsed)}" if elapsed is not None else ""

        match self.phase:
            case "streaming":
                body = "streaming…"
            case "tool":
                body = f"running {self.detail}…" if self.detail else "running tool…"
            case "retrying":
                body = f"retrying ({self.detail})…" if self.detail else "retrying…"
            case "compacting":
                body = "compacting…"
            case _:
                body = "thinking…"
        return f"{spin} {body}{elapsed_part} (Ctrl+C cancel)"


@dataclass
class ScrollState:
    """Manages transcript vertical scroll position and auto-scroll pinning."""

    auto_scroll: bool = True
    offset: int = 0

    def max_scroll(self, total_lines: int, viewport_height: int) -> int:
        return max(0, total_lines - max(1, viewport_height))

    def scroll_by(self, delta: int, *, total_lines: int, viewport_height: int) -> None:
        limit = self.max_scroll(total_lines, viewport_height)
        current = limit if self.auto_scroll else self.offset
        next_offset = max(0, min(current + delta, limit))
        self.offset = next_offset
        self.auto_scroll = next_offset >= limit

    def scroll_to(self, offset: int, *, total_lines: int, viewport_height: int) -> None:
        limit = self.max_scroll(total_lines, viewport_height)
        clamped = max(0, min(offset, limit))
        self.offset = clamped
        self.auto_scroll = clamped >= limit

    def jump_to_bottom(self, *, total_lines: int, viewport_height: int) -> None:
        self.offset = self.max_scroll(total_lines, viewport_height)
        self.auto_scroll = True

    def jump_to_top(self, *, total_lines: int, viewport_height: int) -> None:
        self.offset = 0
        self.auto_scroll = self.max_scroll(total_lines, viewport_height) == 0

    def resolve_scroll(self, *, total_lines: int, viewport_height: int) -> int:
        limit = self.max_scroll(total_lines, viewport_height)
        if self.auto_scroll:
            self.offset = limit
            return limit
        self.offset = max(0, min(self.offset, limit))
        return self.offset

    def lines_below(self, *, total_lines: int, viewport_height: int) -> int:
        if self.auto_scroll:
            return 0
        limit = self.max_scroll(total_lines, viewport_height)
        return max(0, limit - min(self.offset, limit))

    def on_trim(self, removed_lines: int) -> None:
        if not self.auto_scroll and removed_lines > 0:
            self.offset = max(0, self.offset - removed_lines)

    def reset(self) -> None:
        self.auto_scroll = True
        self.offset = 0


def format_header_text(
    *,
    provider_name: str,
    model_id: str,
    permission_mode: str,
    workspace_name: str,
) -> StyleAndTextTuples:
    model_label = (
        f"{provider_name}/{model_id}"
        if provider_name and model_id
        else "setup required (/connect · /model)"
    )
    return [
        ("class:header.accent", " Rath "),
        ("class:header.muted", " · "),
        ("class:header", model_label),
        ("class:header.muted", " · "),
        ("class:header", permission_mode),
        ("class:header.muted", f" · {workspace_name}"),
    ]


def format_status_text(
    *,
    activity_label: str,
    total_tokens: int,
    width: int,
    context_usage: ContextUsage | None,
    lines_below: int,
    auto_scroll: bool,
    total_collapsible_tools: int,
    status_note: str,
    leader_active: bool = False,
    focused: bool = False,
) -> StyleAndTextTuples:
    parts: StyleAndTextTuples = []
    remaining = width

    def add(text: str, accent: bool = False) -> None:
        nonlocal remaining
        value = (" · " if parts else " ") + text
        size = get_cwidth(value)
        if size <= remaining:
            parts.append(("class:status.accent" if accent else "class:status", value))
            remaining -= size

    if leader_active:
        add("[Ctrl+X]", True)
        for hint in (
            "m model",
            "k connect",
            "s settings",
            "l sessions",
            "d latest",
            "D all",
            "n new",
            "y copy",
            "h help",
            "q quit",
        ):
            add(hint)
        return parts
    add(
        activity_label
        if get_cwidth(activity_label) < width
        else activity_label.split(" (Ctrl")[0],
        True,
    )
    if not auto_scroll:
        add(f"[scrolled ↓{lines_below} · Ctrl+G]", True)
    if status_note:
        add(status_note, True)
    if focused:
        for hint in ("Enter toggle", "Ctrl+F full", "Ctrl+R raw", "Esc back"):
            add(hint)
    elif activity_label == "idle":
        add("Ctrl+P commands")
    if total_collapsible_tools and not focused:
        add("Ctrl+O latest")
        add("Alt+↑↓ tools")
    if context_usage is not None:
        pct = context_usage.percent
        add(
            f"ctx ~{pct:.0f}%" if pct is not None else f"ctx ~{context_usage.used} tok",
            pct is not None and pct >= 75,
        )
    if total_tokens:
        add(f"{total_tokens:,} session tokens")
    if activity_label == "idle" and not focused:
        add("Ctrl+X m models")
        add("Ctrl+X l sessions")
    return parts
