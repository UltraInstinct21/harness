"""Monochrome dark-mode styling and terminal sanitization helpers."""

import re
from typing import Any, ClassVar

from prompt_toolkit.styles import Style as PromptStyle
from pygments.style import Style as PygmentsStyle
from pygments.token import (
    Comment,
    Generic,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Token,
)
from rich.syntax import PygmentsSyntaxTheme
from rich.theme import Theme


class _MonochromeDarkPygmentsStyle(PygmentsStyle):
    """Dark-mode monochrome Pygments style (black/grey/white only) for Markdown code."""

    background_color = "#161616"
    default_style = "#e5e5e5"

    styles: ClassVar[dict[Any, str]] = {
        Token: "#e5e5e5",
        Comment: "italic #6e6e6e",
        Keyword: "bold #ffffff",
        Keyword.Type: "#d4d4d4",
        Name: "#e5e5e5",
        Name.Function: "bold #f5f5f5",
        Name.Class: "bold #ffffff",
        Name.Decorator: "#a3a3a3",
        Name.Builtin: "#d4d4d4",
        String: "#bdbdbd",
        Number: "#d4d4d4",
        Operator: "#a3a3a3",
        Punctuation: "#8a8a8a",
        Generic.Heading: "bold #ffffff",
        Generic.Subheading: "bold #d4d4d4",
        Generic.Inserted: "#ffffff",
        Generic.Deleted: "#737373",
    }


MONOCHROME_CODE_THEME = PygmentsSyntaxTheme(_MonochromeDarkPygmentsStyle)

# Strictly shades of black, grey, and white for a clean dark-mode terminal UI.
MONOCHROME_THEME = Theme(
    {
        "primary": "#f2f2f2",
        "secondary": "#a3a3a3",
        "muted": "#6e6e6e",
        "border": "#3a3a3a",
        "accent": "bold #ffffff",
        "tool.name": "bold #e5e5e5",
        "tool.args": "#8a8a8a",
        "status.ok": "#d4d4d4",
        "status.warn": "bold #d4d4d4",
        "status.error": "bold #ffffff on #2a2a2a",
        "diff.add": "#ffffff",
        "diff.remove": "#737373",
        "diff.hunk": "bold #a3a3a3",
        "diff.meta": "#6e6e6e",
        # Markdown overrides (remove Rich's default cyan/yellow/magenta colors)
        "markdown.text": "#f2f2f2",
        "markdown.paragraph": "#f2f2f2",
        "markdown.h1": "bold #ffffff",
        "markdown.h1.border": "#3a3a3a",
        "markdown.h2": "bold #ededed",
        "markdown.h3": "bold #d4d4d4",
        "markdown.h4": "bold #bdbdbd",
        "markdown.h5": "#a3a3a3",
        "markdown.h6": "#8a8a8a",
        "markdown.strong": "bold #ffffff",
        "markdown.em": "italic #d4d4d4",
        "markdown.s": "strike #737373",
        "markdown.code": "#ffffff on #222222",
        "markdown.code_block": "#e5e5e5 on #161616",
        "markdown.link": "underline #d4d4d4",
        "markdown.link_url": "#8a8a8a",
        "markdown.item.bullet": "#8a8a8a",
        "markdown.item.number": "#8a8a8a",
        "markdown.block_quote": "italic #a3a3a3",
        "markdown.hr": "#3a3a3a",
    }
)

PROMPT_STYLE = PromptStyle.from_dict(
    {
        "": "bg:#0e0e0e #f2f2f2",
        "header": "bg:#161616 #d4d4d4",
        "header.accent": "bg:#161616 #ffffff bold",
        "header.muted": "bg:#161616 #737373",
        "transcript": "bg:#0e0e0e #f2f2f2",
        "divider": "bg:#0e0e0e #3a3a3a",
        "input": "bg:#141414 #f2f2f2",
        "prompt": "bg:#141414 #ffffff bold",
        "prompt.muted": "bg:#141414 #737373",
        "prompt.approval": "bg:#222222 #ffffff bold",
        "auto-suggestion": "#5a5a5a",
        "status": "bg:#161616 #8a8a8a",
        "status.accent": "bg:#161616 #e5e5e5 bold",
        "completion-menu": "bg:#1a1a1a #d4d4d4",
        "completion-menu.completion": "bg:#1a1a1a #d4d4d4",
        "completion-menu.completion.current": "bg:#333333 #ffffff bold",
        "completion-menu.meta.completion": "bg:#1a1a1a #737373",
        "completion-menu.meta.completion.current": "bg:#333333 #bdbdbd",
        "scrollbar.background": "bg:#161616",
        "scrollbar.button": "bg:#4a4a4a",
        "scrollbar.track": "bg:#0e0e0e #2c2c2c",
        "scrollbar.thumb": "bg:#0e0e0e #9a9a9a",
        "selection": "bg:#3a3a3a #ffffff",
        "dialog": "bg:#141414 #f2f2f2",
        "dialog.body": "bg:#141414 #f2f2f2",
        "dialog.border": "bg:#141414 #4a4a4a",
        "dialog.input": "bg:#1c1c1c #ffffff",
        "dialog.prompt": "bg:#1c1c1c #ffffff bold",
        "dialog.group": "bg:#141414 #7a7a7a bold",
        "dialog.item": "bg:#141414 #d4d4d4",
        "dialog.item.selected": "bg:#303030 #ffffff bold",
        "dialog.meta": "bg:#141414 #6e6e6e",
        "dialog.meta.selected": "bg:#303030 #bdbdbd",
        "dialog.disabled": "bg:#141414 #4a4a4a",
        "dialog.muted": "bg:#141414 #6e6e6e",
        "frame.border": "bg:#141414 #4a4a4a",
        "frame.label": "bg:#141414 #ffffff bold",
    }
)

# ANSI OSC sequences (e.g. window title, hyperlinks) and CSI sequences (colors, cursor)
_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_OTHER_ESC_RE = re.compile(r"\x1b[@-Z\\-_]")
# Non-printable C0/C1 controls except newline (\n) and tab (\t)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def sanitize_terminal_text(text: str) -> str:
    """Strip ANSI escape sequences and unsafe control chars from untrusted output."""
    cleaned = _OSC_RE.sub("", text)
    cleaned = _CSI_RE.sub("", cleaned)
    cleaned = _OTHER_ESC_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    return _CTRL_RE.sub("", cleaned)
