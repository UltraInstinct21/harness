"""UI state models for HarnessTUI: activity status, elapsed timing, scroll, drafts, and chrome formatting."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

from prompt_toolkit.formatted_text import StyleAndTextTuples

from harness.agent import (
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
from harness.context import ContextUsage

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


@dataclass
class ThroughputTracker:
    """Tracks live and exact completion-token throughput (tok/s)."""

    stream_started_at: float | None = None
    stream_ended_at: float | None = None
    streamed_chars: int = 0
    exact_tokens: int | None = None
    last_tok_per_sec: float | None = None

    def on_turn_start(self) -> None:
        self.stream_started_at = None
        self.stream_ended_at = None
        self.streamed_chars = 0
        self.exact_tokens = None

    def on_text_delta(self, text: str, *, now: float | None = None) -> None:
        if not text:
            return
        ts = time.monotonic() if now is None else now
        if self.stream_started_at is None:
            self.stream_started_at = ts
        self.stream_ended_at = ts
        self.streamed_chars += len(text)
        self.exact_tokens = None

    def on_usage(
        self,
        completion_tokens: int | None,
        *,
        now: float | None = None,
    ) -> None:
        if completion_tokens is None or completion_tokens <= 0:
            return
        self.exact_tokens = completion_tokens
        if self.stream_started_at is None:
            return
        end = (
            self.stream_ended_at
            if self.stream_ended_at is not None
            else (time.monotonic() if now is None else now)
        )
        elapsed = max(0.01, end - self.stream_started_at)
        self.last_tok_per_sec = completion_tokens / elapsed

    def on_turn_end(self, *, now: float | None = None) -> None:
        if (
            self.exact_tokens is None
            and self.stream_started_at is not None
            and self.streamed_chars > 0
        ):
            end = (
                self.stream_ended_at
                if self.stream_ended_at is not None
                else (time.monotonic() if now is None else now)
            )
            elapsed = max(0.05, end - self.stream_started_at)
            self.last_tok_per_sec = (self.streamed_chars / 4.0) / elapsed
        self.stream_started_at = None
        self.stream_ended_at = None
        self.streamed_chars = 0
        self.exact_tokens = None

    def current_rate(self, *, now: float | None = None) -> float | None:
        if (
            self.stream_started_at is not None
            and self.exact_tokens is None
            and self.streamed_chars > 0
        ):
            ts = time.monotonic() if now is None else now
            elapsed = max(0.05, ts - self.stream_started_at)
            return (self.streamed_chars / 4.0) / elapsed
        return self.last_tok_per_sec

    def reset(self) -> None:
        self.stream_started_at = None
        self.stream_ended_at = None
        self.streamed_chars = 0
        self.exact_tokens = None
        self.last_tok_per_sec = None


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
    return [
        ("class:header.accent", " harness "),
        ("class:header.muted", " · "),
        ("class:header", f"{provider_name}/{model_id}"),
        ("class:header.muted", " · "),
        ("class:header", permission_mode),
        ("class:header.muted", f" · {workspace_name}"),
    ]


def format_status_text(
    *,
    activity_label: str,
    total_tokens: int,
    tok_per_sec: float | None = None,
    context_usage: ContextUsage | None,
    lines_below: int,
    auto_scroll: bool,
    collapsed_tools: int,
    total_collapsible_tools: int,
    status_note: str,
    leader_active: bool = False,
) -> StyleAndTextTuples:
    parts: StyleAndTextTuples = [
        ("class:status.accent", f" {activity_label} "),
        (
            "class:status",
            f" · {total_tokens} tokens · {format_tok_per_sec(tok_per_sec)}",
        ),
    ]
    if context_usage is not None:
        if context_usage.percent is not None:
            pct = round(context_usage.percent)
            ctx_style = "class:status.accent" if pct >= 75 else "class:status"
            parts.append((ctx_style, f" · ctx {pct}%"))
        else:
            parts.append(("class:status", f" · ctx {context_usage.used} tok"))
    if not auto_scroll:
        if lines_below > 0:
            parts.append(
                ("class:status.accent", f" · [scrolled ↓{lines_below} · Ctrl+G]")
            )
        else:
            parts.append(("class:status.accent", " · [scrolled]"))
    if leader_active:
        parts.append(
            (
                "class:status.accent",
                " · [Ctrl+X] m model · l sessions · n new · y copy · d tools · c compact · h help · q quit",
            )
        )
    elif status_note:
        parts.append(("class:status", f" · {status_note}"))
    else:
        tool_hint = ""
        if total_collapsible_tools > 0:
            if collapsed_tools > 0:
                tool_hint = f" · click/Ctrl+O expand ({collapsed_tools})"
            else:
                tool_hint = " · click/Ctrl+O collapse"
        parts.append(
            (
                "class:status",
                f"{tool_hint} · Ctrl+X m models · Ctrl+X l sessions · Ctrl+X y copy · Ctrl+X h help",
            )
        )
    return parts
