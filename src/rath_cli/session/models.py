"""Versioned records and iterative traversal of immutable conversation history."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter

from rath_cli.agent import AgentState, StopReason
from rath_cli.agent.events import RunMetrics
from rath_cli.types import Message, ToolCallBlock, ToolResultBlock, Usage

Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Model(Record):
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)


class Metadata(Model):
    workspace: str


class Outcome(Record):
    metrics: RunMetrics | None = None
    run_id: Id
    reason: StopReason | Literal["failed", "cancelled"]


class Entry(Record):
    schema_version: Literal[1] = 1
    id: Id = Field(default_factory=lambda: uuid4().hex)
    parent_id: Id | None
    timestamp: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class Root(Entry):
    type: Literal["session"] = "session"
    parent_id: None = None
    data: Metadata


class MessageEntry(Entry):
    prompt: bool = False
    type: Literal["message"] = "message"
    data: Message


class ModelChange(Entry):
    type: Literal["model"] = "model"
    data: Model


class UsageEntry(Entry):
    type: Literal["usage"] = "usage"
    data: Usage


class RunEnd(Entry):
    type: Literal["run_end"] = "run_end"
    data: Outcome


class Compaction(Entry):
    type: Literal["compaction"] = "compaction"
    covered: int = Field(default=0, ge=0)
    data: str


class Marker(Entry):
    type: Literal["branch", "switch", "turn"]
    data: None = None


SessionEntry = Annotated[
    Root | MessageEntry | ModelChange | UsageEntry | RunEnd | Compaction | Marker,
    Field(discriminator="type"),
]
adapter = TypeAdapter(SessionEntry)


class SessionError(ValueError):
    """A storage or navigation error suitable for display in the CLI."""


class SessionTree:
    def __init__(self, root: Root):
        self.root = root
        self.entries: dict[str, SessionEntry] = {root.id: root}
        self.active = root.id
        self.leaves = {root.id}

    def add(self, entry: SessionEntry) -> None:
        if entry.id in self.entries or entry.parent_id not in self.entries:
            raise SessionError("Duplicate entry or missing parent.")
        if self.entries[entry.parent_id].type == "switch":
            raise SessionError("A switch is not a conversation entry.")
        self.entries[entry.id] = entry
        if entry.type == "switch":
            self.active = entry.parent_id
        else:
            self.leaves.discard(entry.parent_id)
            self.leaves.add(entry.id)
            self.active = entry.id

    def path(self, leaf: str | None = None) -> list[SessionEntry]:
        key = self.active if leaf is None else leaf
        if key not in self.entries:
            raise SessionError("Unknown entry.")
        result = []
        while key is not None:
            entry = self.entries[key]
            result.append(entry)
            key = entry.parent_id
        result.reverse()
        return result

    def model(self) -> Model:
        for entry in reversed(self.path()):
            if isinstance(entry, (Root, ModelChange)):
                return Model(provider=entry.data.provider, model=entry.data.model)
        raise SessionError("Missing session metadata.")

    def resume(self, leaf: str | None = None) -> AgentState:
        """Restore only complete tool exchanges. Never dispatch a tool on load."""
        state = AgentState(session_id=self.root.id)
        pending: set[str] = set()
        exchange: list[Message] = []
        prompt_index = 0
        for entry in self.path(leaf):
            if isinstance(entry, Compaction) and entry.covered:
                if (
                    entry.covered > len(state.messages)
                    or not entry.data
                    or (
                        entry.covered < len(state.messages)
                        and state.messages[entry.covered].role == "tool"
                    )
                ):
                    raise SessionError("Invalid compaction boundary.")
                state.compacted_count = entry.covered
                state.summary = entry.data
            elif isinstance(entry, RunEnd):
                if entry.data.metrics:
                    state.summaries[len(state.messages)] = entry.data.metrics
                if entry.data.reason == "cancelled":
                    state.retain_completed(exchange)
                if entry.data.reason == "cancelled" and prompt_index < len(
                    state.messages
                ):
                    state.cancelled.add(prompt_index)
                prompt_index = len(state.messages)
                pending.clear()
                exchange.clear()
            elif isinstance(entry, UsageEntry):
                state.record_usage(entry.data)
            elif entry.type == "turn":
                state.turns += 1
            elif isinstance(entry, MessageEntry):
                msg = entry.data
                if entry.prompt:
                    prompt_index = len(state.messages)
                if msg.role != "tool" and any(
                    isinstance(block, ToolResultBlock) for block in msg.content
                ):
                    raise SessionError("Unexpected tool result in message.")
                if msg.role == "tool":
                    if (
                        len(msg.content) != 1
                        or not isinstance(result := msg.content[0], ToolResultBlock)
                        or result.tool_call_id not in pending
                    ):
                        raise SessionError("Unmatched tool result in session.")
                    pending.remove(result.tool_call_id)
                    state.tool_calls_executed += 1
                    exchange.append(msg)
                    if not pending:
                        calls_by_id = {
                            b.id: b
                            for b in exchange[0].content
                            if isinstance(b, ToolCallBlock)
                        }
                        for completed in exchange[1:]:
                            block = completed.content[0]
                            if isinstance(block, ToolResultBlock):
                                state.apply_result(
                                    calls_by_id[block.tool_call_id], block
                                )
                        state.messages.extend(exchange)
                        exchange = []
                    continue
                pending.clear()
                exchange = []
                calls = [
                    block.id
                    for block in msg.content
                    if isinstance(block, ToolCallBlock)
                ]
                if calls:
                    if msg.role != "assistant" or len(set(calls)) != len(calls):
                        raise SessionError("Invalid tool calls in session.")
                    pending.update(calls)
                    exchange.append(msg)
                else:
                    state.messages.append(msg)
        return state
