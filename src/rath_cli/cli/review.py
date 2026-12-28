"""Read-only review documents used by approvals, tool history and Git review."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from rich.text import Text

from rath_cli.cli.theme import sanitize_terminal_text
from rath_cli.runtime import LocalRuntime
from rath_cli.tools.builtin import (
    EditFileArgs,
    WriteFileArgs,
    _build_unified_diff,
    plan_edit,
)
from rath_cli.types import Message, ToolCallBlock, ToolResultBlock

_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def numbered_patch(patch: str) -> Text:
    text = Text()
    old = new = None
    for line in sanitize_terminal_text(patch).splitlines():
        if text:
            text.append("\n")
        match = _HUNK.match(line)
        if match:
            old, new = map(int, match.groups())
            text.append(line, style="diff.hunk")
        elif old is not None and new is not None and line.startswith((" ", "-", "+")):
            sign = line[0]
            num = old if sign == "-" else new
            text.append(f"{num:>5} ", style="muted")
            text.append(
                line,
                style={"+": "diff.add", "-": "diff.remove", " ": "secondary"}[sign],
            )
            old += sign != "+"
            new += sign != "-"
        else:
            if not line.startswith("\\"):
                old = new = None
            text.append(line, style="diff.meta")
    return text


def raw_args(args: dict[str, object]) -> Text:
    return Text(
        sanitize_terminal_text(
            json.dumps(args, indent=2, ensure_ascii=False, default=str)
        ),
        style="secondary",
    )


@dataclass
class Review:
    title: str
    body: Text
    # A tuple containing None represents creation of a previously missing file.
    snapshot: tuple[Path, str | None] | None = None


async def approval_review(
    call: ToolCallBlock, runtime: LocalRuntime, *, can_read: bool
) -> Review:
    args = call.arguments
    name = call.name
    title = "Approve " + sanitize_terminal_text(name)
    if name == "shell" and isinstance(args.get("command"), str):
        command = str(args["command"])
        cwd = args.get("cwd") or "."
        if any(sanitize_terminal_text(s) != s for s in (command, str(cwd))):
            # Show escaped bytes instead of silently hiding parts of a command.
            return Review(title, raw_args(args))
        body = Text("$ " + command, style="primary")
        body.append(
            "\nWorking directory  "
            + sanitize_terminal_text(str(runtime.workspace_root / str(cwd))),
            style="secondary",
        )
        if "timeout" in args:
            body.append(
                "\nTimeout  " + sanitize_terminal_text(str(args["timeout"])) + "s"
            )
        return Review(title, body)
    if name not in ("edit_file", "write_file") or not can_read:
        return Review(title, raw_args(args))
    try:
        spec = (EditFileArgs if name == "edit_file" else WriteFileArgs).model_validate(
            args
        )
        path = runtime.resolve_path(spec.path)
        try:
            before = await runtime.read_file(spec.path)
        except FileNotFoundError:
            if isinstance(spec, EditFileArgs):
                raise
            before = None
        after = (
            spec.content
            if isinstance(spec, WriteFileArgs)
            else plan_edit(spec, before or "")[0]
        )
        patch = await asyncio.to_thread(
            _build_unified_diff, spec.path, before or "", after
        )
        action = (
            "Create"
            if before is None
            else "Edit"
            if name == "edit_file"
            else "Overwrite"
        )
        title = f"{action} {sanitize_terminal_text(spec.path)}"
        return Review(
            title,
            numbered_patch(patch)
            if patch
            else Text("Empty file" if before is None else "No changes"),
            (path, before),
        )
    except (ValueError, OSError) as exc:
        text = Text(
            "Preview unavailable · " + sanitize_terminal_text(str(exc)) + "\n",
            style="status.warn",
        )
        text.append_text(raw_args(args))
        return Review(title, text)


def recorded_changes(messages: list[Message]) -> Text:
    text = Text("Session changes · recorded tool results\n", style="accent")
    calls: dict[str, ToolCallBlock] = {}
    for msg in messages:
        for block in msg.content:
            if isinstance(block, ToolCallBlock):
                calls[block.id] = block
            elif isinstance(block, ToolResultBlock) and not block.failed:
                call = calls.pop(block.tool_call_id, None)
                if not call or call.name not in (
                    "edit_file",
                    "write_file",
                    "move_file",
                    "delete_file",
                ):
                    continue
                text.append(
                    "\n"
                    + call.name
                    + "  "
                    + sanitize_terminal_text(
                        str(
                            call.arguments.get("path", call.arguments.get("source", ""))
                        )
                    )
                    + "\n",
                    style="accent",
                )
                text.append_text(numbered_patch(block.content))
                text.append("\n")
    return text


def workspace_changes(root: Path) -> Text:
    """Keep Git output bounded and disable external diff programs and text filters."""

    def git(*args: str) -> str:
        with subprocess.Popen(
            ["git", "--no-pager", "--no-optional-locks", *args],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as proc:
            assert proc.stdout
            data = proc.stdout.read(256_001)
            if len(data) > 256_000:
                proc.kill()
                return (
                    data[:256_000].decode(errors="replace") + "\n… Git output truncated"
                )
            if proc.wait():
                raise ValueError(data.decode(errors="replace").strip())
            return data.decode(errors="replace")

    body = Text()
    try:
        git("rev-parse", "--show-toplevel")
        try:
            base = git("rev-parse", "--short", "HEAD").strip()
        except ValueError:
            base = "empty tree"
        for label, extra in (
            (f"Staged · against {base}", ["--cached"]),
            ("Unstaged · against index", []),
        ):
            patch = git(
                "diff",
                *extra,
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--relative",
                "--",
                ".",
            )
            body.append(label + "\n", style="accent")
            body.append_text(
                numbered_patch(patch) if patch else Text("No changes", style="muted")
            )
            body.append("\n\n")
        files = git("ls-files", "--others", "--exclude-standard", "--", ".")
        body.append("Untracked files\n", style="accent")
        body.append(sanitize_terminal_text(files) or "None", style="secondary")
    except (OSError, ValueError) as exc:
        body.append("Git review unavailable · " + sanitize_terminal_text(str(exc)))
    return body


class ReviewControl(UIControl):
    """A keyboard and wheel scrollable view that never steals the prompt draft."""

    def __init__(self) -> None:
        self.document: Review | None = None
        self.full = False
        self.offset = 0
        self.height = 1
        self.width = 0
        self.lines = []

    def show(self, document: Review | None, *, full: bool = False) -> None:
        self.document = document
        self.full = full
        self.width = self.offset = 0
        self.lines = []

    def scroll(self, delta: int) -> None:
        self.offset = max(0, min(self.offset + delta, len(self.lines) - self.height))

    def create_content(self, width: int, height: int) -> UIContent:
        from rath_cli.cli.tui_transcript import ansi_to_lines, capture_renderer

        self.height = max(1, height)
        if self.document and width != self.width:
            renderer, buf = capture_renderer(width)
            renderer.console.print(self.document.body, overflow="fold")
            self.lines = ansi_to_lines(buf.getvalue())
            self.width = width
        self.scroll(0)
        rows = self.lines[self.offset : self.offset + self.height]
        return UIContent(
            get_line=lambda i: rows[i] if i < len(rows) else [],
            line_count=max(1, len(rows)),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent):
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self.scroll(3)
        elif mouse_event.event_type == MouseEventType.SCROLL_UP:
            self.scroll(-3)
        else:
            return NotImplemented
        return None
