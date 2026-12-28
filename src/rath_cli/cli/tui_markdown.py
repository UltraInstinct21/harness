"""Incremental Markdown buffering and block-level streaming renderer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from rath_cli.cli.render import build_markdown, render_to_ansi

SegmentKind = Literal["block", "list_continuation", "code_continuation"]

_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_LIST_ITEM_RE = re.compile(r"^(?:[-*+] |\d+[.)] )")
_HEADING_RE = re.compile(r"^[ ]{0,3}#{1,6}(?:[ \t]|$)")
_LINK_REF_RE = re.compile(r"^[ ]{0,3}\[[^\]]+\]:[ \t]*\S")

# Freeze tight list chunks after this many complete top-level items so long
# lists stay O(1) per frame instead of re-rendering hundreds of items.
LIST_CHUNK_ITEMS = 16
# Freeze chunks of very long open fenced code blocks after this many lines.
OPEN_CODE_CHUNK_LINES = 48
OPEN_CODE_FREEZE_LINES = 32


@dataclass(frozen=True, slots=True)
class MarkdownSegment:
    """A self-contained Markdown slice that can be rendered and reflowed independently."""

    markdown: str
    kind: SegmentKind = "block"


def _is_fence_close(line: str, marker_char: str, marker_len: int) -> bool:
    stripped = line.rstrip("\r\n")
    indent = len(stripped) - len(stripped.lstrip(" "))
    if indent > 3:
        return False
    body = stripped[indent:].rstrip(" \t")
    return len(body) >= marker_len and set(body) == {marker_char}


def _open_fence(line: str) -> tuple[str, int, str] | None:
    stripped = line.rstrip("\r\n")
    match = _FENCE_OPEN_RE.match(stripped)
    if match is None:
        return None
    marker, info = match.group(1), match.group(2)
    # CommonMark: info string for backtick fences cannot contain backticks.
    if marker[0] == "`" and "`" in info:
        return None
    return marker[0], len(marker), stripped


def _is_indented_continuation(line: str) -> bool:
    return line.startswith(("  ", "\t"))


def _split_completed_blocks(
    text: str,
    *,
    continuing_list: bool = False,
    continuing_code: bool = False,
) -> tuple[list[MarkdownSegment], str, bool, bool]:
    """Split stable completed Markdown blocks from an active streaming tail.

    Returns ``(frozen_segments, remaining_tail, next_continuing_list, next_continuing_code)``.
    """
    if "\n" not in text:
        return [], text, continuing_list, continuing_code

    # Only inspect complete newline-terminated lines; keep any partial last line
    # untouched in the active tail.
    last_nl = text.rfind("\n")
    complete = text[: last_nl + 1]
    partial = text[last_nl + 1 :]
    lines = complete.splitlines(keepends=True)

    segments: list[MarkdownSegment] = []
    block_lines: list[str] = []
    has_non_blank = False
    has_link_ref = False
    list_item_count = 0
    in_list = continuing_list
    in_code_cont = continuing_code

    fence: tuple[str, int, str] | None = None
    fence_body_lines = 0

    def emit_block(raw_lines: list[str], kind: SegmentKind) -> None:
        chunk = "".join(raw_lines).strip("\n")
        if chunk.strip():
            segments.append(MarkdownSegment(markdown=chunk, kind=kind))

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]

        # 1. Inside an open fenced code block
        if fence is not None:
            block_lines.append(line)
            marker_char, marker_len, open_header = fence
            if _is_fence_close(line, marker_char, marker_len):
                kind: SegmentKind = "code_continuation" if in_code_cont else "block"
                emit_block(block_lines, kind)
                block_lines.clear()
                has_non_blank = False
                has_link_ref = False
                list_item_count = 0
                in_list = False
                in_code_cont = False
                fence = None
                fence_body_lines = 0
                i += 1
                continue

            fence_body_lines += 1
            if (
                fence_body_lines >= OPEN_CODE_CHUNK_LINES
                and not has_link_ref
                and block_lines
                and _open_fence(block_lines[0]) is not None
            ):
                # Freeze the earlier slice of a very long open code block so
                # syntax highlighting work stays bounded per streaming frame.
                freeze_end = 1 + OPEN_CODE_FREEZE_LINES
                frozen_slice = block_lines[:freeze_end]
                remaining_slice = block_lines[freeze_end:]
                closing = marker_char * marker_len + "\n"
                kind = "code_continuation" if in_code_cont else "block"
                emit_block([*frozen_slice, closing], kind)
                block_lines = [open_header + "\n", *remaining_slice]
                fence_body_lines = len(remaining_slice)
                in_code_cont = True
            i += 1
            continue

        # 2. Outside fenced code blocks
        opened = _open_fence(line)
        if opened is not None:
            # A fenced code block starts a new top-level block: freeze prior block.
            if has_non_blank and not has_link_ref:
                kind = "list_continuation" if in_list else "block"
                emit_block(block_lines, kind)
                block_lines.clear()
                has_non_blank = False
                list_item_count = 0
                in_list = False
            block_lines.append(line)
            has_non_blank = True
            fence = opened
            fence_body_lines = 0
            i += 1
            continue

        if _LINK_REF_RE.match(line):
            has_link_ref = True

        # Blank line: look ahead to next non-blank line to ensure we don't split
        # a multi-paragraph list item or indented continuation.
        if line.strip() == "":
            if not has_non_blank:
                # Skip leading blank lines before a block.
                i += 1
                continue
            # Scan consecutive blank lines.
            j = i
            while j < n and lines[j].strip() == "":
                j += 1
            if j == n:
                # If a non-indented partial line already started after the blank
                # line(s), we know the preceding block is finalized.
                if (
                    not has_link_ref
                    and partial.strip() != ""
                    and not partial.startswith((" ", "\t"))
                ):
                    kind = "list_continuation" if in_list else "block"
                    emit_block(block_lines, kind)
                    block_lines.clear()
                    has_non_blank = False
                    list_item_count = 0
                    in_list = False
                    in_code_cont = False
                else:
                    block_lines.extend(lines[i:j])
                i = j
                break
            next_line = lines[j]
            if not has_link_ref and not _is_indented_continuation(next_line):
                kind = "list_continuation" if in_list else "block"
                emit_block(block_lines, kind)
                block_lines.clear()
                has_non_blank = False
                list_item_count = 0
                in_list = False
                in_code_cont = False
                i = j
                continue
            # Keep blank lines attached to current block (loose list or link ref).
            block_lines.extend(lines[i:j])
            i = j
            continue

        # ATX heading interrupts a preceding paragraph immediately.
        if (
            has_non_blank
            and not has_link_ref
            and _HEADING_RE.match(line)
            and not _is_indented_continuation(line)
        ):
            kind = "list_continuation" if in_list else "block"
            emit_block(block_lines, kind)
            block_lines.clear()
            has_non_blank = False
            list_item_count = 0
            in_list = False

        # Tight top-level list chunking: freeze after LIST_CHUNK_ITEMS items
        # once the next top-level item begins.
        if _LIST_ITEM_RE.match(line):
            if (
                list_item_count >= LIST_CHUNK_ITEMS
                and has_non_blank
                and not has_link_ref
            ):
                kind = "list_continuation" if in_list else "block"
                emit_block(block_lines, kind)
                block_lines.clear()
                has_non_blank = False
                list_item_count = 0
                in_list = True
            list_item_count += 1

        block_lines.append(line)
        has_non_blank = True
        i += 1

    remaining_tail = "".join(block_lines) + partial
    return segments, remaining_tail, in_list, in_code_cont


def render_markdown_segment(
    segment: MarkdownSegment,
    *,
    width: int,
    is_first: bool,
) -> str:
    """Render one MarkdownSegment to ANSI with seamless inter-segment spacing."""
    if not segment.markdown.strip():
        return ""
    rendered = render_to_ansi(build_markdown(segment.markdown), width=width)
    if segment.kind == "list_continuation":
        # Rich prepends a single blank line before every list; strip it when
        # continuing a tight list so items stay visually adjacent.
        rendered = rendered.removeprefix("\n")
        return rendered
    if segment.kind == "code_continuation":
        rendered = rendered.removeprefix("\n")
        return rendered
    # Standard top-level block: separate from prior content with a blank line
    # unless Rich already started the renderable with one (lists / code blocks).
    if is_first:
        return "\n" + rendered
    if not rendered.startswith("\n"):
        return "\n" + rendered
    return rendered


class IncrementalMarkdownStream:
    """Buffers streaming Markdown deltas in O(1) and freezes completed blocks.

    Avoids O(N^2) string concatenation on deltas and O(N^2) Rich re-parsing of
    earlier completed blocks as an assistant message grows.
    """

    def __init__(self) -> None:
        self._pending_chunks: list[str] = []
        self._frozen_segments: list[MarkdownSegment] = []
        self._tail: str = ""
        self._continuing_list: bool = False
        self._continuing_code: bool = False
        self._has_any_text: bool = False

    def __bool__(self) -> bool:
        return self._has_any_text

    def append(self, delta: str) -> None:
        """Append a sanitized text delta in O(1) without concatenating."""
        if not delta:
            return
        self._pending_chunks.append(delta)
        self._has_any_text = True

    def _drain_pending(self) -> None:
        if self._pending_chunks:
            self._tail = self._tail + "".join(self._pending_chunks)
            self._pending_chunks.clear()

    @property
    def text(self) -> str:
        """Full accumulated Markdown text so far."""
        if not self._has_any_text:
            return ""
        # Reconstruct with original block separation
        self._drain_pending()
        if not self._frozen_segments:
            return self._tail
        chunks: list[str] = []
        for idx, seg in enumerate(self._frozen_segments):
            if idx > 0:
                chunks.append(
                    "\n"
                    if seg.kind in ("list_continuation", "code_continuation")
                    else "\n\n"
                )
            chunks.append(seg.markdown)
        if self._tail:
            sep = "\n" if (self._continuing_list or self._continuing_code) else "\n\n"
            chunks.append(sep)
            chunks.append(self._tail)
        return "".join(chunks)

    @property
    def frozen_count(self) -> int:
        return len(self._frozen_segments)

    def advance(self) -> tuple[list[MarkdownSegment], MarkdownSegment | None]:
        """Drain pending chunks, freeze newly completed blocks, and return active tail.

        Returns ``(newly_frozen_segments, active_tail_segment)``.
        """
        self._drain_pending()
        newly_frozen, self._tail, self._continuing_list, self._continuing_code = (
            _split_completed_blocks(
                self._tail,
                continuing_list=self._continuing_list,
                continuing_code=self._continuing_code,
            )
        )
        if newly_frozen:
            self._frozen_segments.extend(newly_frozen)

        tail_segment: MarkdownSegment | None = None
        if self._tail.strip():
            tail_kind: SegmentKind = (
                "code_continuation"
                if self._continuing_code
                else ("list_continuation" if self._continuing_list else "block")
            )
            tail_segment = MarkdownSegment(markdown=self._tail, kind=tail_kind)
        return newly_frozen, tail_segment

    def finalize(self, fallback: str = "") -> list[MarkdownSegment]:
        """Flush all remaining text into final segments and reset the stream."""
        newly_frozen, tail_segment = self.advance()
        final_segments = list(newly_frozen)
        if tail_segment is not None:
            final_segments.append(tail_segment)
        elif not self._has_any_text and fallback.strip():
            # Split large fallback messages into segments too so reflow stays fast.
            frozen, rem, cont_list, cont_code = _split_completed_blocks(fallback)
            final_segments.extend(frozen)
            if rem.strip():
                rem_kind: SegmentKind = (
                    "code_continuation"
                    if cont_code
                    else ("list_continuation" if cont_list else "block")
                )
                final_segments.append(MarkdownSegment(markdown=rem, kind=rem_kind))
        self.reset()
        return final_segments

    def reset(self) -> None:
        self._pending_chunks.clear()
        self._frozen_segments.clear()
        self._tail = ""
        self._continuing_list = False
        self._continuing_code = False
        self._has_any_text = False
