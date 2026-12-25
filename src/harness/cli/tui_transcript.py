"""Block-based TUI transcript with line caching, resize reflow, memory cap, and collapsible tool outputs."""

from __future__ import annotations

import io
import json
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from itertools import groupby

from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples, to_formatted_text
from prompt_toolkit.formatted_text.utils import fragment_list_to_text, split_lines
from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from rich import box
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.text import Text

from harness.cli.render import TerminalRenderer, _format_tool_args, render_to_ansi
from harness.cli.theme import MONOCHROME_THEME, sanitize_terminal_text
from harness.cli.tui_clipboard import (
    SelectionPoint,
    extract_selection_text,
    highlight_line_selection,
)
from harness.cli.tui_markdown import MarkdownSegment, render_markdown_segment
from harness.types import ToolResultBlock

DEFAULT_MAX_TRANSCRIPT_LINES = 10_000
DEFAULT_MAX_TRANSCRIPT_BLOCKS = 2_000
SYNC_REFLOW_BLOCK_LIMIT = 80

TOOL_COLLAPSE_LINE_THRESHOLD = 4
TOOL_COLLAPSE_CHAR_THRESHOLD = 240
TOOL_EXPANDED_MAX_LINES = 200
_TOOL_ERROR_PREVIEW_CHARS = 120


def ansi_to_lines(ansi: str) -> list[StyleAndTextTuples]:
    """Convert an ANSI string into compact prompt_toolkit StyleAndTextTuples lines."""
    if not ansi:
        return []
    # Rich terminates each block with a newline. Keep intentional blank lines.
    fragments = to_formatted_text(ANSI(ansi.removesuffix("\n")))
    # ANSI emits one tuple per character; coalesce runs of matching style.
    return [
        [
            (style, fragment_list_to_text(list(run)))
            for style, run in groupby(line, key=lambda item: item[0])
        ]
        for line in split_lines(fragments)
    ]


def capture_renderer(width: int) -> tuple[TerminalRenderer, io.StringIO]:
    """Create a TerminalRenderer writing truecolor monochrome ANSI at ``width``."""
    buf = io.StringIO()
    console = Console(
        file=buf,
        theme=MONOCHROME_THEME,
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
        width=max(40, width),
        height=25,
    )
    return (
        TerminalRenderer(
            console=console,
            err_console=console,
            render_markdown_on_complete=True,
        ),
        buf,
    )


def _render_diff_lines(diff_output: str, *, max_lines: int) -> Text:
    text = Text()
    lines = sanitize_terminal_text(diff_output).splitlines()
    shown = lines[:max_lines]
    for idx, line in enumerate(shown):
        if idx > 0:
            text.append("\n")
        if line.startswith(("+++", "---")):
            text.append(line, style="diff.meta")
        elif line.startswith("@@"):
            text.append(line, style="diff.hunk")
        elif line.startswith("+"):
            text.append(line, style="diff.add")
        elif line.startswith("-"):
            text.append(line, style="diff.remove")
        else:
            text.append(line, style="secondary")
    if len(lines) > max_lines:
        text.append(
            f"\n... ({len(lines) - max_lines} more diff lines)",
            style="muted",
        )
    return text


def _diff_stats(diff_body: str) -> str:
    added = 0
    removed = 0
    for line in diff_body.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return f"+{added} -{removed}"


def _render_plain_output(content: str, *, max_lines: int) -> Text:
    lines = content.splitlines()
    shown = lines[:max_lines]
    text = Text("\n".join(shown), style="secondary")
    if len(lines) > max_lines:
        text.append(
            f"\n... ({len(lines) - max_lines} more lines)",
            style="muted",
        )
    return text


def is_tool_output_collapsible(
    tool_name: str,
    result: ToolResultBlock,
    *,
    arguments: Mapping[str, object] | None = None,
) -> bool:
    """Return True when a tool execution has details that can expand/collapse."""
    cleaned = sanitize_terminal_text(result.content).strip()
    if cleaned:
        return True
    return bool(arguments)


def _format_duration_ms(duration_ms: float | None) -> str:
    if duration_ms is None:
        return ""
    if duration_ms < 1000:
        return f" · {round(duration_ms)}ms"
    return f" · {duration_ms / 1000:.1f}s"


def _render_tool_args_detail(arguments: Mapping[str, object]) -> Text:
    try:
        formatted = json.dumps(dict(arguments), indent=2, default=str)
    except TypeError:
        formatted = repr(dict(arguments))
    cleaned = sanitize_terminal_text(formatted)
    text = Text("args:\n", style="muted")
    text.append(cleaned, style="tool.args")
    return text


def render_tool_result_ansi(
    tool_name: str,
    result: ToolResultBlock,
    *,
    width: int,
    collapsed: bool,
    collapsible: bool,
    arguments: Mapping[str, object] | None = None,
    duration_ms: float | None = None,
) -> str:
    """Render a tool execution block with click/Ctrl+O expand/collapse affordances."""
    renderer, buf = capture_renderer(width)
    console = renderer.console
    cleaned = sanitize_terminal_text(result.content).strip()
    lines = cleaned.splitlines() if cleaned else []
    line_count = len(lines)
    has_diff = tool_name == "edit_file" and "--- a/" in result.content
    args_inline = _format_tool_args(dict(arguments)) if arguments else ""
    dur_str = _format_duration_ms(duration_ms)

    def _build_panel_body() -> RenderableType:
        parts: list[RenderableType] = []
        if arguments:
            parts.append(_render_tool_args_detail(arguments))
        if has_diff:
            diff_body = result.content[result.content.find("--- a/") :]
            parts.append(
                _render_diff_lines(diff_body, max_lines=TOOL_EXPANDED_MAX_LINES)
            )
        elif cleaned:
            parts.append(
                _render_plain_output(cleaned, max_lines=TOOL_EXPANDED_MAX_LINES)
            )
        return Group(*parts) if len(parts) > 1 else parts[0]

    if result.is_error:
        header = Text("  × ", style="status.error")
        header.append(f" {tool_name} ", style="status.error")
        if args_inline:
            header.append(f"({args_inline})", style="tool.args")
        if dur_str:
            header.append(dur_str, style="muted")
        if collapsible and collapsed:
            first_line = lines[0] if lines else ""
            if len(first_line) > _TOOL_ERROR_PREVIEW_CHARS:
                first_line = first_line[: _TOOL_ERROR_PREVIEW_CHARS - 3] + "..."
            if first_line:
                header.append(f"  {first_line}", style="secondary")
            header.append(
                f"  ▸ {line_count} lines · click/Ctrl+O expand",
                style="muted",
            )
            console.print(header)
            return buf.getvalue()

        if not collapsible:
            preview = cleaned
            if len(preview) > 300:
                preview = preview[:297] + "..."
            header.append(f"  {preview}", style="secondary")
            console.print(header)
            return buf.getvalue()

        header.append(f"  ▾ {line_count} lines · click/Ctrl+O collapse", style="muted")
        console.print(header)
        console.print(
            Panel(
                _build_panel_body(),
                box=box.SIMPLE,
                border_style="border",
                padding=(0, 2),
            )
        )
        return buf.getvalue()

    # Non-error tool completion
    header = Text("  ✓ ", style="status.ok")
    header.append(tool_name, style="tool.name")
    if args_inline:
        header.append(f"({args_inline})", style="tool.args")
    if dur_str:
        header.append(dur_str, style="muted")
    if collapsible and collapsed:
        if has_diff:
            diff_body = result.content[result.content.find("--- a/") :]
            stats = _diff_stats(diff_body)
            header.append(
                f"  ▸ diff {stats} · {line_count} lines · click/Ctrl+O expand",
                style="muted",
            )
        else:
            first_line = next((ln.strip() for ln in lines if ln.strip()), "")
            if len(first_line) > 52:
                first_line = first_line[:49] + "..."
            detail = f"{line_count} lines" if line_count else "details"
            if first_line:
                header.append(f"  ▸ {first_line}", style="muted")
                header.append(f" ({detail} · click/Ctrl+O expand)", style="muted")
            else:
                header.append(f"  ▸ {detail} · click/Ctrl+O expand", style="muted")
        console.print(header)
        return buf.getvalue()

    if collapsible:
        detail = f"{line_count} lines" if line_count else "details"
        header.append(f"  ▾ {detail} · click/Ctrl+O collapse", style="muted")
    console.print(header)

    if collapsible and (has_diff or cleaned or arguments):
        console.print(
            Panel(
                _build_panel_body(),
                box=box.SIMPLE,
                border_style="border",
                padding=(0, 2),
            )
        )
    return buf.getvalue()


@dataclass
class TranscriptBlock:
    """One logical transcript entry with width-aware cached lines."""

    render_fn: Callable[[int], str]
    rendered_width: int = 0
    lines: list[StyleAndTextTuples] = field(default_factory=list)
    reflowable: bool = True

    def ensure_rendered(self, width: int) -> list[StyleAndTextTuples]:
        target = max(40, width)
        if not self.lines or (self.reflowable and self.rendered_width != target):
            self.lines = ansi_to_lines(self.render_fn(target))
            self.rendered_width = target
        return self.lines

    def rerender(self, width: int) -> list[StyleAndTextTuples]:
        target = max(40, width)
        self.lines = ansi_to_lines(self.render_fn(target))
        self.rendered_width = target
        return self.lines


class ToolOutputBlock(TranscriptBlock):
    """Transcript block for a tool result that can expand and collapse in place."""

    def __init__(
        self,
        tool_name: str,
        result: ToolResultBlock,
        *,
        arguments: Mapping[str, object] | None = None,
        duration_ms: float | None = None,
        collapsed: bool | None = None,
    ) -> None:
        self.tool_name = tool_name
        self.result = result
        self.arguments: dict[str, object] | None = (
            dict(arguments) if arguments is not None else None
        )
        self.duration_ms = duration_ms
        self.collapsible = is_tool_output_collapsible(
            tool_name, result, arguments=self.arguments
        )
        self.collapsed = (
            self.collapsible if collapsed is None else (collapsed and self.collapsible)
        )
        super().__init__(render_fn=self._render, reflowable=True)

    def _render(self, width: int) -> str:
        return render_tool_result_ansi(
            self.tool_name,
            self.result,
            width=width,
            collapsed=self.collapsed,
            collapsible=self.collapsible,
            arguments=self.arguments,
            duration_ms=self.duration_ms,
        )

    def toggle(self, width: int) -> bool:
        if not self.collapsible:
            return False
        self.collapsed = not self.collapsed
        self.rerender(width)
        return True

    def set_collapsed(self, collapsed: bool, width: int) -> bool:
        if not self.collapsible or self.collapsed == collapsed:
            return False
        self.collapsed = collapsed
        self.rerender(width)
        return True


def make_markdown_block(
    segment: MarkdownSegment,
    *,
    is_first: bool,
    width: int,
    pre_rendered_lines: list[StyleAndTextTuples] | None = None,
) -> TranscriptBlock:
    """Create a reflowable Markdown transcript block (optionally with pre-rendered lines)."""

    def _render(w: int) -> str:
        return render_markdown_segment(segment, width=w, is_first=is_first)

    block = TranscriptBlock(render_fn=_render, reflowable=True)
    if pre_rendered_lines is not None:
        block.lines = pre_rendered_lines
        block.rendered_width = max(40, width)
    else:
        block.ensure_rendered(width)
    return block


def make_static_ansi_block(ansi: str, *, width: int) -> TranscriptBlock:
    """Create a block from pre-rendered ANSI text."""
    block = TranscriptBlock(
        render_fn=lambda _w: ansi,
        rendered_width=max(40, width),
        lines=ansi_to_lines(ansi),
        reflowable=False,
    )
    return block


def make_render_block(
    render_fn: Callable[[int], str],
    *,
    width: int,
) -> TranscriptBlock:
    """Create a width-aware reflowable block from a ``width -> ansi`` function."""
    block = TranscriptBlock(render_fn=render_fn, reflowable=True)
    block.ensure_rendered(width)
    return block


class TranscriptControl(UIControl):
    """Serve cached transcript lines with bounded memory, reflow on resize, and collapsible tools."""

    def __init__(
        self,
        *,
        get_cursor_position: Callable[[], Point],
        on_scroll: Callable[[int], None],
        initial_width: int = 80,
        max_lines: int = DEFAULT_MAX_TRANSCRIPT_LINES,
        max_blocks: int = DEFAULT_MAX_TRANSCRIPT_BLOCKS,
        on_width_change: Callable[[int], None] | None = None,
        on_trim: Callable[[int], None] | None = None,
        on_invalidate: Callable[[], None] | None = None,
        on_copy: Callable[[str], object] | None = None,
    ) -> None:
        self._blocks: deque[TranscriptBlock] = deque()
        self._trimmed_blocks: int = 0
        self._trim_notice_lines: list[StyleAndTextTuples] = []
        self._preview_lines: list[StyleAndTextTuples] = []
        self._committed_line_count: int = 0
        # Flat line cache: [trim_notice?] + committed_block_lines + preview_lines
        self.lines: list[StyleAndTextTuples] = []

        self._rendered_width: int = max(40, initial_width)
        self._max_lines: int = max(100, max_lines)
        self._max_blocks: int = max(10, max_blocks)

        self._get_cursor_position = get_cursor_position
        self._on_scroll = on_scroll
        self._on_width_change = on_width_change
        self._on_trim = on_trim
        self._on_invalidate = on_invalidate
        self._on_copy = on_copy

        self._selection_anchor: SelectionPoint | None = None
        self._selection_extent: SelectionPoint | None = None
        self._selecting: bool = False

    @property
    def rendered_width(self) -> int:
        return self._rendered_width

    @property
    def block_count(self) -> int:
        return len(self._blocks)

    @property
    def trimmed_blocks(self) -> int:
        return self._trimmed_blocks

    @property
    def text(self) -> str:
        return "\n".join(fragment_list_to_text(line) for line in self.lines)

    @property
    def selected_text(self) -> str:
        if (
            self._selection_anchor is None
            or self._selection_extent is None
            or self._selection_anchor == self._selection_extent
        ):
            return ""
        return extract_selection_text(
            self.lines, self._selection_anchor, self._selection_extent
        )

    def clear_selection(self) -> None:
        self._selection_anchor = None
        self._selection_extent = None
        self._selecting = False

    def clear(self) -> None:
        self._blocks.clear()
        self._trimmed_blocks = 0
        self._trim_notice_lines.clear()
        self._preview_lines.clear()
        self._committed_line_count = 0
        self.lines.clear()
        self.clear_selection()

    def _rebuild_flat_lines(self) -> None:
        rebuilt: list[StyleAndTextTuples] = []
        if self._trim_notice_lines:
            rebuilt.extend(self._trim_notice_lines)
        for block in self._blocks:
            rebuilt.extend(block.lines)
        self._committed_line_count = len(rebuilt)
        if self._preview_lines:
            rebuilt.extend(self._preview_lines)
        self.lines = rebuilt

    def _update_trim_notice(self) -> None:
        if self._trimmed_blocks <= 0:
            self._trim_notice_lines = []
            return
        ansi = render_to_ansi(
            Text(
                f"  … earlier transcript trimmed ({self._trimmed_blocks} blocks omitted) …",
                style="muted",
            ),
            width=self._rendered_width,
        )
        self._trim_notice_lines = ansi_to_lines(ansi)

    def _enforce_limits(self) -> None:
        if (
            self._committed_line_count <= self._max_lines
            and len(self._blocks) <= self._max_blocks
        ):
            return

        removed_lines = 0
        removed_any = False
        old_notice_len = len(self._trim_notice_lines)
        # Always keep at least the newest block.
        while len(self._blocks) > 1 and (
            self._committed_line_count - removed_lines > self._max_lines
            or len(self._blocks) > self._max_blocks
        ):
            oldest = self._blocks.popleft()
            removed_lines += len(oldest.lines)
            self._trimmed_blocks += 1
            removed_any = True

        if not removed_any:
            return

        self._update_trim_notice()
        new_notice_len = len(self._trim_notice_lines)
        # Remove evicted lines from the front (after any old notice) and update notice.
        del self.lines[: old_notice_len + removed_lines]
        if self._trim_notice_lines:
            self.lines[0:0] = self._trim_notice_lines
        delta_removed = removed_lines - (new_notice_len - old_notice_len)
        self._committed_line_count -= delta_removed
        if self._on_trim is not None and delta_removed > 0:
            self._on_trim(delta_removed)

    def append_block(self, block: TranscriptBlock) -> None:
        """Append a committed block right before any active streaming preview."""
        lines = block.ensure_rendered(self._rendered_width)
        self._blocks.append(block)
        if lines:
            insert_at = self._committed_line_count
            if self._preview_lines:
                self.lines[insert_at:insert_at] = lines
            else:
                self.lines.extend(lines)
            self._committed_line_count += len(lines)
        self._enforce_limits()

    def append(self, ansi: str) -> None:
        """Append raw pre-rendered ANSI text as a committed block."""
        if not ansi:
            return
        self.append_block(make_static_ansi_block(ansi, width=self._rendered_width))

    def set_preview_lines(self, lines: list[StyleAndTextTuples]) -> None:
        """Replace only the active streaming tail lines without touching committed blocks."""
        self._preview_lines = list(lines)
        self.lines[self._committed_line_count :] = self._preview_lines

    def clear_preview(self) -> None:
        if self._preview_lines or len(self.lines) > self._committed_line_count:
            self._preview_lines.clear()
            del self.lines[self._committed_line_count :]

    def reflow(self, width: int) -> bool:
        """Reflow all reflowable blocks to ``width``. Returns True if any block changed."""
        target = max(40, width)
        if target == self._rendered_width:
            return False
        self._rendered_width = target
        changed = False
        for block in self._blocks:
            if block.reflowable and block.rendered_width != target:
                block.rerender(target)
                changed = True
        if self._trimmed_blocks > 0:
            self._update_trim_notice()
            changed = True
        if changed:
            self._rebuild_flat_lines()
            self._enforce_limits()
        return changed

    def toggle_latest_tool(self) -> bool:
        """Toggle expand/collapse on the most recent collapsible tool result."""
        for block in reversed(self._blocks):
            if (
                isinstance(block, ToolOutputBlock)
                and block.collapsible
                and block.toggle(self._rendered_width)
            ):
                self._rebuild_flat_lines()
                self._enforce_limits()
                return True
        return False

    def toggle_all_tools(self) -> bool:
        """Expand all collapsible tool results if any are collapsed; else collapse all."""
        tool_blocks = [
            block
            for block in self._blocks
            if isinstance(block, ToolOutputBlock) and block.collapsible
        ]
        if not tool_blocks:
            return False
        any_collapsed = any(block.collapsed for block in tool_blocks)
        target_collapsed = not any_collapsed
        changed = False
        for block in tool_blocks:
            if block.set_collapsed(target_collapsed, self._rendered_width):
                changed = True
        if changed:
            self._rebuild_flat_lines()
            self._enforce_limits()
        return changed

    def toggle_tool_at_line(self, line_index: int) -> bool:
        """Toggle a collapsible tool block if ``line_index`` falls inside it."""
        cursor = len(self._trim_notice_lines)
        if line_index < cursor:
            return False
        for block in self._blocks:
            next_cursor = cursor + len(block.lines)
            if cursor <= line_index < next_cursor:
                if (
                    isinstance(block, ToolOutputBlock)
                    and block.collapsible
                    and block.toggle(self._rendered_width)
                ):
                    self._rebuild_flat_lines()
                    self._enforce_limits()
                    return True
                return False
            cursor = next_cursor
        return False

    def collapsible_tool_counts(self) -> tuple[int, int]:
        """Return ``(collapsed_count, total_collapsible_count)``."""
        total = 0
        collapsed = 0
        for block in self._blocks:
            if isinstance(block, ToolOutputBlock) and block.collapsible:
                total += 1
                if block.collapsed:
                    collapsed += 1
        return collapsed, total

    def create_content(self, width: int, height: int) -> UIContent:
        target = max(40, width)
        if target != self._rendered_width:
            if len(self._blocks) <= SYNC_REFLOW_BLOCK_LIMIT:
                self.reflow(target)
                if self._on_width_change is not None:
                    self._on_width_change(target)
            elif self._on_width_change is not None:
                self._on_width_change(target)
            else:
                self.reflow(target)
        anchor = self._selection_anchor
        extent = self._selection_extent
        has_selection = anchor is not None and extent is not None and anchor != extent

        def _get_line(i: int) -> StyleAndTextTuples:
            if not self.lines or i < 0 or i >= len(self.lines):
                return []
            line = self.lines[i]
            if has_selection and anchor is not None and extent is not None:
                return highlight_line_selection(line, i, anchor, extent)
            return line

        return UIContent(
            get_line=_get_line,
            line_count=max(1, len(self.lines)),
            cursor_position=self._get_cursor_position(),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent):  # type: ignore[override]
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self._on_scroll(-3)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self._on_scroll(3)
            return None

        pos: SelectionPoint = (mouse_event.position.y, mouse_event.position.x)
        if (
            mouse_event.event_type == MouseEventType.MOUSE_DOWN
            and mouse_event.button == MouseButton.LEFT
        ):
            self._selection_anchor = pos
            self._selection_extent = pos
            self._selecting = True
            return None

        if mouse_event.event_type == MouseEventType.MOUSE_MOVE and self._selecting:
            self._selection_extent = pos
            return None

        if (
            mouse_event.event_type == MouseEventType.MOUSE_UP
            and mouse_event.button == MouseButton.LEFT
        ):
            was_selecting = self._selecting
            self._selecting = False
            if (
                was_selecting
                and self._selection_anchor is not None
                and self._selection_anchor != pos
            ):
                self._selection_extent = pos
                selected = self.selected_text
                if selected and self._on_copy is not None:
                    self._on_copy(selected)
                return None

            self.clear_selection()
            if self.toggle_tool_at_line(mouse_event.position.y):
                if self._on_invalidate is not None:
                    self._on_invalidate()
                return None
            return None
        return NotImplemented
