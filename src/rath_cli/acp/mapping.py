"""Pure translation helpers between Harness domain types and ACP schema objects."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from acp import schema as acp_schema

from rath_cli.agent import (
    AgentEvent,
    AgentTextDeltaEvent,
    StopReason,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
)
from rath_cli.permissions import ApprovalOutcome, PermissionMode
from rath_cli.tools.workflow import TodoItem
from rath_cli.types import Message, TextBlock, ToolCallBlock, ToolResultBlock

AcpToolKind = Literal[
    "read",
    "edit",
    "delete",
    "move",
    "search",
    "execute",
    "think",
    "fetch",
    "switch_mode",
    "other",
]
AcpStopReason = Literal[
    "end_turn",
    "max_tokens",
    "max_turn_requests",
    "refusal",
    "cancelled",
]

_TOOL_KINDS: dict[str, AcpToolKind] = {
    "read_file": "read",
    "list_dir": "read",
    "load_skill": "read",
    "write_file": "edit",
    "edit_file": "edit",
    "delete_file": "delete",
    "move_file": "move",
    "glob": "search",
    "grep": "search",
    "shell": "execute",
    "web_fetch": "fetch",
    "todo_write": "think",
    "ask_user": "other",
}

_MODE_DESCRIPTIONS: tuple[tuple[PermissionMode, str, str], ...] = (
    ("read_only", "Read Only", "Read files only; writes and shell denied"),
    ("ask", "Ask", "Ask before writes, shell commands, and external tools"),
    ("workspace", "Workspace", "Allow workspace files; ask before shell and external tools"),
    ("unrestricted", "Unrestricted", "Allow all tools without asking"),
)

VALID_ACP_MODES: frozenset[str] = frozenset(m[0] for m in _MODE_DESCRIPTIONS)


def tool_kind_for(tool_name: str) -> AcpToolKind:
    """Classify a Harness or MCP tool name into an ACP ``ToolKind``."""
    return _TOOL_KINDS.get(tool_name, "other")


def tool_title(call: ToolCallBlock) -> str:
    """Build a concise human-readable title for a tool invocation."""
    if not call.arguments:
        return call.name
    parts: list[str] = []
    for key, value in call.arguments.items():
        rendered = repr(value)
        if len(rendered) > 48:
            rendered = rendered[:45] + "..."
        parts.append(f"{key}={rendered}")
    summary = ", ".join(parts)
    title = f"{call.name}({summary})"
    if len(title) > 120:
        return title[:117] + "..."
    return title


def extract_prompt_text(prompt_blocks: Sequence[Any]) -> str:
    """Flatten ACP prompt content blocks into a single user prompt string."""
    parts: list[str] = []
    for block in prompt_blocks:
        if isinstance(block, acp_schema.TextContentBlock):
            if block.text:
                parts.append(block.text)
        elif isinstance(block, acp_schema.EmbeddedResourceContentBlock):
            res = block.resource
            if isinstance(res, acp_schema.TextResourceContents):
                parts.append(f"[resource: {res.uri}]\n{res.text}")
            else:
                parts.append(f"[binary resource: {res.uri}]")
        elif isinstance(block, acp_schema.ResourceContentBlock):
            parts.append(f"[resource link: {block.uri} ({block.name})]")
        elif isinstance(block, acp_schema.ImageContentBlock):
            parts.append(f"[image attachment: {block.mime_type}]")
        elif isinstance(block, acp_schema.AudioContentBlock):
            parts.append(f"[audio attachment: {block.mime_type}]")
    return "\n\n".join(parts).strip()


def map_stop_reason(
    reason: StopReason | None,
    *,
    cancelled: bool = False,
) -> AcpStopReason:
    """Translate a Harness ``StopReason`` into an ACP ``PromptResponse.stop_reason``."""
    if cancelled:
        return "cancelled"
    if reason in (None, "completed"):
        return "end_turn"
    if reason == "max_tokens":
        return "max_tokens"
    return "max_turn_requests"


def build_permission_options() -> list[acp_schema.PermissionOption]:
    """Return the standard ACP permission choices mapped to Harness ApprovalOutcomes."""
    return [
        acp_schema.PermissionOption(
            option_id="allow_once",
            name="Allow once",
            kind="allow_once",
        ),
        acp_schema.PermissionOption(
            option_id="allow_always",
            name="Allow for session",
            kind="allow_always",
        ),
        acp_schema.PermissionOption(
            option_id="reject_once",
            name="Deny",
            kind="reject_once",
        ),
    ]


def map_permission_outcome(
    response: acp_schema.RequestPermissionResponse,
) -> ApprovalOutcome:
    """Convert an ACP ``RequestPermissionResponse`` into a Harness ``ApprovalOutcome``."""
    outcome = response.outcome
    if isinstance(outcome, acp_schema.AllowedOutcome):
        if outcome.option_id == "allow_once":
            return "allow_once"
        if outcome.option_id == "allow_always":
            return "allow_session"
    return "deny"


def session_mode_state(current: PermissionMode) -> acp_schema.SessionModeState:
    """Build ACP ``SessionModeState`` reflecting Harness permission modes."""
    return acp_schema.SessionModeState(
        current_mode_id=current,
        available_modes=[
            acp_schema.SessionMode(id=mode_id, name=label, description=desc)
            for mode_id, label, desc in _MODE_DESCRIPTIONS
        ],
    )


def todos_to_plan_update(todos: Sequence[TodoItem]) -> acp_schema.AgentPlanUpdate:
    """Convert Harness ``TodoItem`` entries into an ACP ``AgentPlanUpdate``."""
    entries: list[acp_schema.PlanEntry] = []
    for item in todos:
        status: Literal["pending", "in_progress", "completed"]
        if item.status == "in_progress":
            status = "in_progress"
        elif item.status == "completed":
            status = "completed"
        else:
            status = "pending"
        entries.append(
            acp_schema.PlanEntry(
                content=item.content,
                priority="medium",
                status=status,
            )
        )
    return acp_schema.AgentPlanUpdate(session_update="plan", entries=entries)


def event_to_session_updates(
    event: AgentEvent,
    *,
    todos: Sequence[TodoItem] = (),
) -> list[Any]:
    """Translate a single Harness ``AgentEvent`` into zero or more ACP session updates."""
    if isinstance(event, AgentTextDeltaEvent):
        if not event.text:
            return []
        return [
            acp_schema.AgentMessageChunk(
                session_update="agent_message_chunk",
                content=acp_schema.TextContentBlock(type="text", text=event.text),
            )
        ]

    if isinstance(event, ToolExecutionStartedEvent):
        call = event.tool_call
        return [
            acp_schema.ToolCallStart(
                session_update="tool_call",
                tool_call_id=call.id,
                title=tool_title(call),
                name=call.name,
                kind=tool_kind_for(call.name),
                status="in_progress",
                raw_input=dict(call.arguments),
            )
        ]

    if isinstance(event, ToolExecutionCompletedEvent):
        res = event.result
        updates: list[Any] = [
            acp_schema.ToolCallProgress(
                session_update="tool_call_update",
                tool_call_id=res.tool_call_id,
                name=event.tool_name,
                kind=tool_kind_for(event.tool_name),
                status="failed" if res.failed else "completed",
                content=[
                    acp_schema.ContentToolCallContent(
                        type="content",
                        content=acp_schema.TextContentBlock(
                            type="text", text=res.content
                        ),
                    )
                ],
                raw_output=res.content,
            )
        ]
        if event.tool_name == "todo_write" and not res.failed and todos:
            updates.append(todos_to_plan_update(todos))
        return updates

    return []


def history_to_session_updates(messages: Sequence[Message]) -> list[Any]:
    """Convert persisted Harness conversation history into ACP replay updates."""
    updates: list[Any] = []
    call_names: dict[str, str] = {}

    for msg in messages:
        if msg.role == "user":
            if msg.text:
                updates.append(
                    acp_schema.UserMessageChunk(
                        session_update="user_message_chunk",
                        content=acp_schema.TextContentBlock(type="text", text=msg.text),
                    )
                )
        elif msg.role == "assistant":
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text:
                    updates.append(
                        acp_schema.AgentMessageChunk(
                            session_update="agent_message_chunk",
                            content=acp_schema.TextContentBlock(
                                type="text", text=block.text
                            ),
                        )
                    )
                elif isinstance(block, ToolCallBlock):
                    call_names[block.id] = block.name
                    updates.append(
                        acp_schema.ToolCallStart(
                            session_update="tool_call",
                            tool_call_id=block.id,
                            title=tool_title(block),
                            name=block.name,
                            kind=tool_kind_for(block.name),
                            status="in_progress",
                            raw_input=dict(block.arguments),
                        )
                    )
        elif msg.role == "tool":
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    name = call_names.get(block.tool_call_id, "tool")
                    updates.append(
                        acp_schema.ToolCallProgress(
                            session_update="tool_call_update",
                            tool_call_id=block.tool_call_id,
                            name=name,
                            kind=tool_kind_for(name),
                            status="failed" if block.failed else "completed",
                            content=[
                                acp_schema.ContentToolCallContent(
                                    type="content",
                                    content=acp_schema.TextContentBlock(
                                        type="text", text=block.content
                                    ),
                                )
                            ],
                            raw_output=block.content,
                        )
                    )
    return updates
