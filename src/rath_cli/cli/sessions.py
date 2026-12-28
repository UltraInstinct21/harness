"""Translate agent events into durable records without storing provider configuration."""

import os
from pathlib import Path

from rath_cli.agent import AgentEvent, AgentState
from rath_cli.session import (
    Compaction,
    Marker,
    MessageEntry,
    Metadata,
    Model,
    ModelChange,
    Outcome,
    RunEnd,
    SessionEntry,
    SessionError,
    SessionStore,
    SessionTree,
    UsageEntry,
)
from rath_cli.types import ToolCallBlock, ToolResultBlock, Usage


def resolve_id(prefix: str, ids: list[str]) -> str:
    matches = [key for key in ids if key.startswith(prefix)]
    if len(matches) != 1:
        raise SessionError("Ambiguous ID." if matches else "No matching ID.")
    return matches[0]


def select(store: SessionStore, prefix: str = "") -> SessionTree:
    ids = store.list_sessions()
    if not ids:
        raise SessionError("No saved sessions in this workspace.")
    return store.load(resolve_id(prefix, ids) if prefix else ids[0])


class Conversation:
    """Each writer follows its own tip, even when another process appends."""

    def __init__(
        self, store: SessionStore, workspace: Path, tree: SessionTree | None = None
    ):
        self.store = store
        self.covered = (
            max(
                (e.covered for e in tree.path() if isinstance(e, Compaction)), default=0
            )
            if tree
            else 0
        )
        self.workspace = str(workspace)
        self.session_id = tree.root.id if tree else None
        self.tip = tree.active if tree else None
        self.model = tree.model() if tree else None
        if tree and tree.root.data.workspace != self.workspace:
            raise SessionError("Session belongs to another workspace.")

    def tree(self) -> SessionTree:
        if not self.session_id:
            raise SessionError("Send a prompt first or use /resume.")
        tree = self.store.load(self.session_id)
        if self.tip:
            tree.active = self.tip
        return tree

    def _append(self, entry: SessionEntry) -> None:
        assert self.session_id is not None
        self.store.append(self.session_id, entry)
        self.tip = entry.id

    def prepare(self, state: AgentState, provider: str, model: str) -> None:
        current = Model(provider=provider, model=model)
        if not self.session_id:
            tree = self.store.create(
                Metadata(workspace=self.workspace, provider=provider, model=model)
            )
            self.tip = self.session_id = tree.root.id
        elif current != self.model:
            self._append(ModelChange(parent_id=self.tip, data=current))
        state.session_id = self.session_id
        self.model = current

    def save_usage(self, usage: Usage) -> None:
        self._append(UsageEntry(parent_id=self.tip, data=usage))

    def save_summary(self, state: AgentState) -> None:
        if state.compacted_count > self.covered:
            self._append(
                Compaction(
                    parent_id=self.tip,
                    covered=state.compacted_count,
                    data=state.summary,
                )
            )
            self.covered = state.compacted_count

    def record(self, event: AgentEvent, state: AgentState) -> None:
        match event.type:
            case "run_started" | "message_completed" | "tool_execution_completed":
                self._append(
                    MessageEntry(
                        parent_id=self.tip,
                        data=state.messages[-1],
                        prompt=event.type == "run_started",
                    )
                )
            case "turn_started":
                self.save_summary(state)
                self._append(Marker(parent_id=self.tip, type="turn"))
            case "usage_updated":
                self.save_usage(event.turn_usage)
            case "run_completed" | "run_failed" | "run_cancelled":
                reason = (
                    event.stop_reason
                    if event.type == "run_completed"
                    else ("failed" if event.type == "run_failed" else "cancelled")
                )
                self._append(
                    RunEnd(
                        parent_id=self.tip,
                        data=Outcome(
                            run_id=event.run_id,
                            reason=reason,
                            metrics=getattr(event, "metrics", None),
                        ),
                    )
                )

    def export(self, path: Path) -> None:
        tree = self.tree()
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "w",
            encoding="utf-8",
        ) as file:
            for entry in tree.path():
                file.write(entry.model_dump_json() + "\n")


def describe(entry: SessionEntry) -> str:
    if isinstance(entry, MessageEntry):
        msg = entry.data
        detail = " ".join(msg.text.split())[:60]
        for block in msg.content:
            if isinstance(block, ToolCallBlock):
                detail += f" → {block.name}"
            elif isinstance(block, ToolResultBlock):
                detail += f" result {block.tool_call_id}"
        return f"{msg.role} {detail}"
    if isinstance(entry, ModelChange):
        return f"model {entry.data.model}"
    if isinstance(entry, RunEnd):
        return entry.data.reason
    return entry.type


def tree_lines(tree: SessionTree, *, leaves_only: bool = False) -> list[str]:
    children: dict[str, list[str]] = {}
    for entry in tree.entries.values():
        if entry.parent_id and entry.type != "switch":
            children.setdefault(entry.parent_id, []).append(entry.id)
    stack = [(tree.root.id, "", "")]
    lines = []
    while stack:
        key, prefix, connector = stack.pop()
        if not leaves_only or key in tree.leaves:
            label = "*" if key == tree.active else " "
            fork = "" if leaves_only else prefix + connector
            lines.append(f"{label} {fork}{key[:12]}  {describe(tree.entries[key])}")
        child_ids = children.get(key, [])
        if len(child_ids) == 1:
            stack.append((child_ids[0], prefix, connector))
        else:
            for i, child in reversed(list(enumerate(child_ids))):
                last = i == len(child_ids) - 1
                indent = prefix + (
                    "│ " if connector == "├ " else "  " if connector else ""
                )
                stack.append((child, indent, "└ " if last else "├ "))
    return lines
