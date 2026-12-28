"""Workflow & user-interaction tools: todo_write and ask_user."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rath_cli.tools.base import Tool
from rath_cli.types import FrozenModel

TodoStatus = Literal["pending", "in_progress", "completed", "cancelled"]

_STATUS_MARKERS: dict[TodoStatus, str] = {
    "pending": "[ ]",
    "in_progress": "[~]",
    "completed": "[x]",
    "cancelled": "[-]",
}


class TodoItem(FrozenModel):
    """Single task entry managed by ``todo_write``."""

    id: str = Field(min_length=1, max_length=64, description="Short unique task ID.")
    content: str = Field(
        min_length=1, max_length=300, description="Concise task description."
    )
    status: TodoStatus = Field(default="pending", description="Current task status.")


class TodoWriteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    todos: list[TodoItem] = Field(
        max_length=50,
        description="Complete updated checklist (replaces previous list).",
    )

    @model_validator(mode="after")
    def _check_unique_ids(self) -> TodoWriteArgs:
        seen: set[str] = set()
        for item in self.todos:
            if item.id in seen:
                raise ValueError(f"Duplicate todo id: {item.id!r}")
            seen.add(item.id)
        return self


def format_todos(todos: Sequence[TodoItem]) -> str:
    """Format a task list into a compact, readable checklist summary."""
    if not todos:
        return "Tasks: 0 items (cleared)"

    completed = sum(1 for item in todos if item.status == "completed")
    in_progress = sum(1 for item in todos if item.status == "in_progress")
    header = f"Tasks: {completed}/{len(todos)} completed"
    if in_progress:
        header += f" ({in_progress} in progress)"

    lines = [header]
    for item in todos:
        marker = _STATUS_MARKERS[item.status]
        lines.append(f"{marker} {item.id}: {item.content}")
    return "\n".join(lines)


def make_todo_write_tool(
    *,
    on_update: Callable[[list[TodoItem]], None] | None = None,
) -> Tool:
    stored: list[TodoItem] = []

    async def _handle(args: TodoWriteArgs) -> str:
        items = list(args.todos)
        stored[:] = items
        if on_update is not None:
            on_update(items)
        return format_todos(items)

    return Tool(
        name="todo_write",
        description="Replace the session task checklist to track multi-step work. Call this tool directly with the full list whenever a task starts or finishes. Keep IDs stable. Send an empty list to clear.",
        args_model=TodoWriteArgs,
        handler=_handle,
    )


class AskUserArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=1, max_length=1000, description="Concise question for the user."
    )
    options: list[str] | None = Field(
        default=None,
        min_length=2,
        max_length=6,
        description="Optional suggested choices (user may also type a custom reply).",
    )


QuestionHandler = Callable[[AskUserArgs], str | Awaitable[str]]


def make_ask_user_tool(handler: QuestionHandler | None = None) -> Tool:
    async def _handle(args: AskUserArgs) -> str:
        if handler is None:
            return (
                "Interactive user input is unavailable in non-interactive mode. "
                "Make a reasonable assumption and proceed."
            )
        answer = handler(args)
        if inspect.isawaitable(answer):
            answer = await answer
        cleaned = str(answer).strip()
        if not cleaned:
            return "User provided no answer or cancelled the prompt."
        return f"User answer: {cleaned}"

    return Tool(
        name="ask_user",
        description="Ask the user a clarifying question (with optional choices) and wait for their reply.",
        args_model=AskUserArgs,
        handler=_handle,
        no_timeout=True,
    )
