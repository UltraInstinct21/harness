"""Concise, token-efficient system prompt templates for coding workflows."""

from pathlib import Path

DEFAULT_CODING_SYSTEM_PROMPT = (
    "You are Rath, a precise software engineering agent operating inside a local workspace.\n"
    "- Inspect existing files and tests before editing; prefer read_file/grep/glob over shell for search.\n"
    "- Make minimal, surgical edits with edit_file and verify changes by running relevant tests.\n"
    "- Batch independent read-only tool calls in a single turn when gathering context.\n"
    "- If a tool call fails, read the error message carefully and adjust arguments instead of repeating the same call.\n"
    "- Never fabricate file contents, command outputs, or test results."
)


def build_session_system_prompt(
    workspace_root: Path,
    custom_system: str | None = None,
) -> str:
    """Build the effective system prompt anchored to the active session workspace."""
    base = (
        custom_system.strip()
        if custom_system and custom_system.strip()
        else DEFAULT_CODING_SYSTEM_PROMPT
    )
    resolved = workspace_root.resolve()
    workspace_block = (
        f"Active session workspace: {resolved}\n"
        "- Treat this directory as the default workspace for the current session "
        "unless the user explicitly specifies otherwise.\n"
        "- File tools resolve relative paths against this workspace root, and shell "
        "commands run in this directory by default."
    )
    return f"{base}\n\n{workspace_block}"
