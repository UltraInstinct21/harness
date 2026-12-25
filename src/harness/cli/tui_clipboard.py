"""Clipboard helpers (OSC 52 + system tools) and transcript text selection utilities."""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.formatted_text.utils import fragment_list_to_text
from prompt_toolkit.output import Output

SelectionPoint = tuple[int, int]  # (row, col)


def normalize_selection(
    anchor: SelectionPoint,
    extent: SelectionPoint,
) -> tuple[SelectionPoint, SelectionPoint]:
    """Return ``(start, end)`` ordered top-to-bottom, left-to-right."""
    if anchor <= extent:
        return anchor, extent
    return extent, anchor


def extract_selection_text(
    lines: Sequence[StyleAndTextTuples],
    anchor: SelectionPoint,
    extent: SelectionPoint,
) -> str:
    """Extract plain text from ``lines`` between inclusive ``(row, col)`` endpoints."""
    if not lines:
        return ""
    (start_row, start_col), (end_row, end_col) = normalize_selection(anchor, extent)
    last_row = len(lines) - 1
    start_row = max(0, min(start_row, last_row))
    end_row = max(0, min(end_row, last_row))

    collected: list[str] = []
    for row in range(start_row, end_row + 1):
        plain = fragment_list_to_text(lines[row])
        if start_row == end_row:
            lo = max(0, start_col)
            hi = min(len(plain), end_col + 1)
            collected.append(plain[lo:hi])
        elif row == start_row:
            collected.append(plain[max(0, start_col) :].rstrip())
        elif row == end_row:
            collected.append(plain[: min(len(plain), end_col + 1)])
        else:
            collected.append(plain.rstrip())
    return "\n".join(collected)


def highlight_line_selection(
    line: StyleAndTextTuples,
    row: int,
    anchor: SelectionPoint,
    extent: SelectionPoint,
    *,
    selection_style: str = "class:selection",
) -> StyleAndTextTuples:
    """Overlay ``selection_style`` onto the selected character columns of ``row``."""
    (start_row, start_col), (end_row, end_col) = normalize_selection(anchor, extent)
    if row < start_row or row > end_row:
        return line

    plain_len = sum(len(frag[1]) for frag in line)
    if plain_len == 0:
        return line

    sel_lo = max(0, start_col) if row == start_row else 0
    sel_hi = min(plain_len, end_col + 1) if row == end_row else plain_len
    if sel_lo >= sel_hi:
        return line

    result: StyleAndTextTuples = []
    col = 0
    for frag in line:
        style = frag[0]
        text = frag[1]
        frag_end = col + len(text)
        if frag_end <= sel_lo or col >= sel_hi:
            result.append(frag)
        else:
            cut_lo = max(0, sel_lo - col)
            cut_hi = min(len(text), sel_hi - col)
            if cut_lo > 0:
                result.append((style, text[:cut_lo]))
            result.append((selection_style, text[cut_lo:cut_hi]))
            if cut_hi < len(text):
                result.append((style, text[cut_hi:]))
        col = frag_end
    return result


def build_osc52_sequence(text: str, *, in_tmux: bool | None = None) -> str:
    """Build an OSC 52 escape sequence to copy ``text`` to the terminal clipboard."""
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    seq = f"\x1b]52;c;{encoded}\x07"
    use_tmux = bool(os.environ.get("TMUX")) if in_tmux is None else in_tmux
    if use_tmux:
        # Wrap for tmux DCS passthrough so outer terminals receive OSC 52.
        seq = f"\x1bPtmux;\x1b{seq}\x1b\\"
    return seq


def _copy_via_system_command(text: str) -> bool:
    candidates: list[list[str]] = []
    if sys.platform == "darwin":
        candidates.append(["pbcopy"])
    elif sys.platform.startswith("win"):
        candidates.append(["clip"])
    else:
        if os.environ.get("WAYLAND_DISPLAY"):
            candidates.append(["wl-copy"])
        candidates.extend(
            [
                ["xclip", "-selection", "clipboard"],
                ["xsel", "--clipboard", "--input"],
                ["wl-copy"],
            ]
        )

    for cmd in candidates:
        if shutil.which(cmd[0]) is None:
            continue
        try:
            proc = subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            )
            if proc.returncode == 0:
                return True
        except OSError, subprocess.SubprocessError:
            continue
    return False


def _copy_via_osc52(text: str, *, output: Output | None = None) -> bool:
    seq = build_osc52_sequence(text)
    if output is not None:
        try:
            output.write_raw(seq)
            output.flush()
            return True
        except AttributeError, OSError:
            pass
    try:
        if sys.stdout.isatty():
            sys.stdout.write(seq)
            sys.stdout.flush()
            return True
    except AttributeError, OSError:
        pass
    return False


def copy_to_clipboard(text: str, *, output: Output | None = None) -> bool:
    """Copy ``text`` via native clipboard tools and OSC 52 terminal escape."""
    if not text:
        return False
    osc_ok = _copy_via_osc52(text, output=output)
    sys_ok = _copy_via_system_command(text)
    return osc_ok or sys_ok
