"""Interactive 1-column scrollbar control with accurate thumb sizing and click/drag scrubbing."""

from __future__ import annotations

from collections.abc import Callable

from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType


def compute_thumb(
    total_lines: int,
    viewport_height: int,
    scroll_offset: int,
) -> tuple[int, int] | None:
    """Compute ``(thumb_top, thumb_height)`` for a half-open thumb range.

    Returns ``None`` when all lines fit inside the viewport.
    """
    if viewport_height <= 0 or total_lines <= viewport_height:
        return None
    max_scroll = total_lines - viewport_height
    clamped = max(0, min(scroll_offset, max_scroll))
    thumb_height = max(
        1,
        min(viewport_height, round((viewport_height * viewport_height) / total_lines)),
    )
    max_top = viewport_height - thumb_height
    if max_top <= 0 or max_scroll <= 0:
        return 0, viewport_height
    thumb_top = round((clamped / max_scroll) * max_top)
    return max(0, min(thumb_top, max_top)), thumb_height


class InteractiveScrollbarControl(UIControl):
    """Clickable, draggable monochrome scrollbar paired with a transcript window."""

    def __init__(
        self,
        *,
        get_metrics: Callable[[], tuple[int, int, int]],
        on_scroll_to: Callable[[int], None],
        on_scroll_by: Callable[[int], None],
    ) -> None:
        self._get_metrics = get_metrics
        self._on_scroll_to = on_scroll_to
        self._on_scroll_by = on_scroll_by
        self._dragging = False
        self._drag_anchor = 0
        self._last_height = 1

    def _offset_for_thumb_top(
        self,
        thumb_top: int,
        *,
        total_lines: int,
        viewport_height: int,
        thumb_height: int,
    ) -> int:
        max_scroll = max(0, total_lines - viewport_height)
        max_top = max(0, viewport_height - thumb_height)
        if max_scroll == 0 or max_top == 0:
            return 0
        clamped_top = max(0, min(thumb_top, max_top))
        return round((clamped_top / max_top) * max_scroll)

    def create_content(self, width: int, height: int) -> UIContent:
        self._last_height = max(1, height)
        total_lines, viewport_height, scroll_offset = self._get_metrics()
        effective_height = max(1, height)
        thumb = compute_thumb(
            total_lines,
            viewport_height or effective_height,
            scroll_offset,
        )

        rows: list[StyleAndTextTuples] = []
        if thumb is None:
            for _ in range(effective_height):
                rows.append([("class:scrollbar.track", " ")])
        else:
            thumb_top, thumb_height = thumb
            thumb_end = thumb_top + thumb_height
            for row in range(effective_height):
                if thumb_top <= row < thumb_end:
                    rows.append([("class:scrollbar.thumb", "┃")])
                else:
                    rows.append([("class:scrollbar.track", "│")])

        return UIContent(
            get_line=lambda i: rows[i] if 0 <= i < len(rows) else [],
            line_count=len(rows),
            cursor_position=Point(x=0, y=0),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent):  # type: ignore[override]
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self._on_scroll_by(-3)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self._on_scroll_by(3)
            return None

        total_lines, viewport_height, scroll_offset = self._get_metrics()
        effective_height = max(1, viewport_height or self._last_height)
        thumb = compute_thumb(total_lines, effective_height, scroll_offset)
        if thumb is None:
            self._dragging = False
            return NotImplemented

        thumb_top, thumb_height = thumb
        y = max(0, min(mouse_event.position.y, effective_height - 1))

        if (
            mouse_event.event_type == MouseEventType.MOUSE_DOWN
            and mouse_event.button == MouseButton.LEFT
        ):
            self._dragging = True
            if thumb_top <= y < thumb_top + thumb_height:
                self._drag_anchor = y - thumb_top
            else:
                self._drag_anchor = thumb_height // 2
                target_top = y - self._drag_anchor
                self._on_scroll_to(
                    self._offset_for_thumb_top(
                        target_top,
                        total_lines=total_lines,
                        viewport_height=effective_height,
                        thumb_height=thumb_height,
                    )
                )
            return None

        if mouse_event.event_type == MouseEventType.MOUSE_MOVE and self._dragging:
            target_top = y - self._drag_anchor
            self._on_scroll_to(
                self._offset_for_thumb_top(
                    target_top,
                    total_lines=total_lines,
                    viewport_height=effective_height,
                    thumb_height=thumb_height,
                )
            )
            return None

        if mouse_event.event_type == MouseEventType.MOUSE_UP and self._dragging:
            self._dragging = False
            return None

        return NotImplemented
