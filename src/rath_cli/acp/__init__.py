"""Agent Client Protocol (ACP) interoperability adapter for Harness."""

from rath_cli.acp.agent import HarnessAcpAgent
from rath_cli.acp.mapping import (
    VALID_ACP_MODES,
    build_permission_options,
    event_to_session_updates,
    extract_prompt_text,
    history_to_session_updates,
    map_permission_outcome,
    map_stop_reason,
    session_mode_state,
    todos_to_plan_update,
    tool_kind_for,
    tool_title,
)

__all__ = [
    "VALID_ACP_MODES",
    "HarnessAcpAgent",
    "build_permission_options",
    "event_to_session_updates",
    "extract_prompt_text",
    "history_to_session_updates",
    "map_permission_outcome",
    "map_stop_reason",
    "session_mode_state",
    "todos_to_plan_update",
    "tool_kind_for",
    "tool_title",
]
