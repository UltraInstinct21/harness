"""Execution permission policies for tool calls.

Security boundary notes:
- A local shell can access anything permitted by the current OS user.
- Workspace path validation guards file tools, not arbitrary shell commands.
- Permission modes are execution policies, not strong security sandboxes.
- ``read_only`` mode explicitly denies ``shell`` execution because shell
  commands are not read-only.
"""

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from rath_cli.types import ToolCallBlock

PermissionMode = Literal["read_only", "ask", "workspace", "unrestricted"]
PolicyAction = Literal["allow", "deny", "ask"]
ApprovalOutcome = Literal["allow_once", "allow_session", "deny"]
ApprovalHandler = Callable[
    [ToolCallBlock], ApprovalOutcome | Awaitable[ApprovalOutcome]
]

DEFAULT_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {"read_file", "list_dir", "glob", "grep", "todo_write", "ask_user", "load_skill"}
)
DEFAULT_WORKSPACE_WRITE_TOOLS: frozenset[str] = frozenset(
    {"write_file", "edit_file", "delete_file", "move_file"}
)


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    """Result of authorizing a single tool call against a PermissionPolicy."""

    allowed: bool
    reason: str = ""


class PermissionPolicy:
    """Configurable permission policy supporting headless and interactive modes."""

    def __init__(
        self,
        mode: PermissionMode = "workspace",
        *,
        tool_overrides: dict[str, PolicyAction] | None = None,
        read_only_tools: set[str] | frozenset[str] | None = None,
        workspace_write_tools: set[str] | frozenset[str] | None = None,
        approval_handler: ApprovalHandler | None = None,
    ) -> None:
        self._mode: PermissionMode = mode
        self._tool_overrides: dict[str, PolicyAction] = dict(tool_overrides or {})
        self._read_only_tools: frozenset[str] = (
            frozenset(read_only_tools)
            if read_only_tools is not None
            else DEFAULT_READ_ONLY_TOOLS
        )
        self._workspace_write_tools: frozenset[str] = (
            frozenset(workspace_write_tools)
            if workspace_write_tools is not None
            else DEFAULT_WORKSPACE_WRITE_TOOLS
        )
        self._approval_handler = approval_handler
        self._session_approved: set[str] = set()

    @property
    def mode(self) -> PermissionMode:
        return self._mode

    @property
    def session_approved(self) -> frozenset[str]:
        return frozenset(self._session_approved)

    @property
    def tool_overrides(self) -> dict[str, PolicyAction]:
        return dict(self._tool_overrides)

    def resolve_action(self, tool_name: str) -> PolicyAction:
        """Determine whether ``tool_name`` is allowed, denied, or requires approval."""
        if tool_name in self._tool_overrides:
            return self._tool_overrides[tool_name]

        if tool_name in self._session_approved:
            return "allow"

        if self._mode == "unrestricted":
            return "allow"

        if self._mode == "read_only":
            return "allow" if tool_name in self._read_only_tools else "deny"

        if self._mode == "workspace":
            if (
                tool_name in self._read_only_tools
                or tool_name in self._workspace_write_tools
            ):
                return "allow"
            return "ask"

        # mode == "ask"
        return "allow" if tool_name in self._read_only_tools else "ask"

    async def authorize(self, call: ToolCallBlock) -> PermissionDecision:
        """Authorize a ``ToolCallBlock``. Never blocks in headless mode."""
        action = self.resolve_action(call.name)

        if action == "allow":
            return PermissionDecision(allowed=True)

        if action == "deny":
            return PermissionDecision(
                allowed=False,
                reason=f"Tool '{call.name}' is denied by '{self._mode}' permission policy.",
            )

        # action == "ask"
        if self._approval_handler is None:
            return PermissionDecision(
                allowed=False,
                reason=(
                    f"Tool '{call.name}' requires approval, but no approval handler "
                    "is configured (headless mode)."
                ),
            )

        outcome = self._approval_handler(call)
        if inspect.isawaitable(outcome):
            outcome = await outcome

        if outcome == "allow_once":
            return PermissionDecision(allowed=True)
        if outcome == "allow_session":
            self._session_approved.add(call.name)
            return PermissionDecision(allowed=True)

        return PermissionDecision(
            allowed=False,
            reason=f"Execution of tool '{call.name}' was denied.",
        )
