import difflib
from collections.abc import Callable
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from rath_cli.runtime.base import CommandResult, Runtime
from rath_cli.tools.base import (
    DEFAULT_MAX_OUTPUT_CHARS,
    Tool,
    ToolOutput,
    truncate_head_tail,
)
from rath_cli.tools.fs import (
    make_delete_file_tool,
    make_glob_tool,
    make_grep_tool,
    make_list_dir_tool,
    make_move_file_tool,
)
from rath_cli.tools.registry import ToolRegistry
from rath_cli.tools.web import make_web_fetch_tool
from rath_cli.tools.workflow import (
    QuestionHandler,
    TodoItem,
    make_ask_user_tool,
    make_todo_write_tool,
)
from rath_cli.types import ToolDetails

_DEFAULT_MAX_OUTPUT_CHARS = DEFAULT_MAX_OUTPUT_CHARS


class ReadFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        min_length=1, description="Relative path to the file inside the workspace."
    )
    start_line: int | None = Field(
        default=None, ge=1, description="1-based first line to read (inclusive)."
    )
    end_line: int | None = Field(
        default=None, ge=1, description="1-based last line to read (inclusive)."
    )

    @model_validator(mode="after")
    def _check_range(self) -> ReadFileArgs:
        if (
            self.start_line is not None
            and self.end_line is not None
            and self.end_line < self.start_line
        ):
            raise ValueError("end_line must be greater than or equal to start_line")
        return self


def make_read_file_tool(
    runtime: Runtime,
    *,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: ReadFileArgs) -> str:
        content = await runtime.read_file(args.path)
        if content == "":
            return f"{args.path} (empty file)"

        lines = content.splitlines()
        total_lines = len(lines)

        start = args.start_line if args.start_line is not None else 1
        end = (
            min(args.end_line, total_lines)
            if args.end_line is not None
            else total_lines
        )

        if start > total_lines:
            raise ValueError(
                f"start_line ({start}) exceeds file length ({total_lines} lines)"
            )

        selected = lines[start - 1 : end]
        width = len(str(end))
        numbered = "\n".join(
            f"{line_no:>{width}} | {line}"
            for line_no, line in enumerate(selected, start=start)
        )

        header = f"{args.path} (lines {start}-{end} of {total_lines}):\n"
        return truncate_head_tail(
            header + numbered,
            max_output_chars,
            spill_dir=spill_dir,
            label="read_file",
        )

    return Tool(
        name="read_file",
        description=(
            "Read a UTF-8 text file from the workspace with 1-based line numbers. "
            "Optionally specify start_line and end_line to read a slice."
        ),
        args_model=ReadFileArgs,
        handler=_handle,
    )


class WriteFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        min_length=1, description="Relative path to write inside the workspace."
    )
    content: str = Field(description="Full UTF-8 text content to write.")
    create_parents: bool = Field(
        default=True, description="Create missing parent directories if needed."
    )


def make_write_file_tool(runtime: Runtime) -> Tool:
    async def _handle(args: WriteFileArgs) -> str:
        await runtime.write_file(
            args.path,
            args.content,
            create_parents=args.create_parents,
        )
        line_count = len(args.content.splitlines())
        byte_count = len(args.content.encode("utf-8"))
        return f"Wrote {line_count} lines ({byte_count} bytes) to {args.path}"

    return Tool(
        name="write_file",
        description=(
            "Create or atomically overwrite a UTF-8 text file in the workspace. "
            "Preserves existing file permissions when replacing an existing file."
        ),
        args_model=WriteFileArgs,
        handler=_handle,
    )


class EditOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old_text: str = Field(
        min_length=1, description="Exact text snippet to find and replace."
    )
    new_text: str = Field(
        description="Replacement text (may be empty to delete old_text)."
    )
    replace_all: bool = Field(
        default=False,
        description="Replace every occurrence. If False, fails when old_text matches more than once.",
    )


class EditFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, description="Relative path to the file to edit.")
    old_text: str | None = Field(
        default=None,
        min_length=1,
        description="Exact text snippet to replace (single-edit mode).",
    )
    new_text: str | None = Field(
        default=None,
        description="Replacement text in single-edit mode (may be empty to delete).",
    )
    replace_all: bool = Field(
        default=False,
        description="Replace every occurrence in single-edit mode.",
    )
    edits: list[EditOperation] | None = Field(
        default=None,
        min_length=1,
        description="Ordered list of edits applied atomically in a single file write.",
    )

    @model_validator(mode="after")
    def _validate_edit_mode(self) -> EditFileArgs:
        if self.edits is not None:
            if self.old_text is not None or self.new_text is not None:
                raise ValueError(
                    "Provide either 'edits' or 'old_text'/'new_text', not both."
                )
            return self
        if self.old_text is None or self.new_text is None:
            raise ValueError(
                "Provide either 'edits' or both 'old_text' and 'new_text'."
            )
        return self


def _apply_edit(
    original: str,
    old_text: str,
    new_text: str,
    *,
    replace_all: bool,
    path: str,
) -> tuple[str, int]:
    """Perform exact search-and-replace, handling CRLF files cleanly."""
    if old_text == new_text:
        raise ValueError("old_text and new_text are identical; nothing to change.")

    target_old = old_text
    target_new = new_text

    # If the file uses CRLF and the LLM passed LF, adapt old/new to CRLF so
    # exact matching works AND the file's original line endings are preserved.
    if target_old not in original and "\r\n" in original and "\r\n" not in target_old:
        crlf_old = target_old.replace("\n", "\r\n")
        if crlf_old in original:
            target_old = crlf_old
            target_new = target_new.replace("\n", "\r\n")

    count = original.count(target_old)
    if count == 0:
        raise ValueError(f"old_text not found in {path!r}.")
    if count > 1 and not replace_all:
        raise ValueError(
            f"Ambiguous edit in {path!r}: old_text matched {count} times. "
            "Include more surrounding context or set replace_all=True."
        )

    if replace_all:
        updated = original.replace(target_old, target_new)
        return updated, count
    updated = original.replace(target_old, target_new, 1)
    return updated, 1


def plan_edit(args: EditFileArgs, original: str) -> tuple[str, int]:
    if args.edits is not None:
        operations = args.edits
    else:
        assert args.old_text is not None and args.new_text is not None
        operations = [
            EditOperation(
                old_text=args.old_text,
                new_text=args.new_text,
                replace_all=args.replace_all,
            )
        ]

    current = original
    total_replacements = 0
    for idx, op in enumerate(operations, start=1):
        try:
            current, replacements = _apply_edit(
                current,
                op.old_text,
                op.new_text,
                replace_all=op.replace_all,
                path=args.path,
            )
        except ValueError as exc:
            if len(operations) > 1:
                raise ValueError(f"Edit #{idx} failed: {exc}") from exc
            raise
        total_replacements += replacements

    return current, total_replacements


def _build_unified_diff(path: str, before: str, after: str) -> str:
    diff_lines = list(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            n=3,
        )
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in diff_lines
    )


def diff_counts(patch: str) -> tuple[int, int]:
    added = removed = 0
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("@@ "):
            in_hunk = True
        elif in_hunk:
            added += line.startswith("+")
            removed += line.startswith("-")
    return added, removed


def make_edit_file_tool(
    runtime: Runtime,
    *,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: EditFileArgs) -> ToolOutput:
        original = await runtime.read_file(args.path)
        current, total_replacements = plan_edit(args, original)
        await runtime.write_file(args.path, current, create_parents=False)

        diff = _build_unified_diff(args.path, original, current)
        summary = f"Applied {total_replacements} replacement(s) in {args.path}:\n{diff}"
        added, removed = diff_counts(diff)
        return ToolOutput(
            truncate_head_tail(
                summary,
                max_output_chars,
                spill_dir=spill_dir,
                label="edit_file",
            ),
            ToolDetails(added=added, removed=removed),
        )

    return Tool(
        name="edit_file",
        description=(
            "Edit an existing workspace file using exact text replacement (single edit via "
            "old_text/new_text, or atomic multi-edit via edits=[...]). Returns a unified diff."
        ),
        args_model=EditFileArgs,
        handler=_handle,
    )


class ShellArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(
        min_length=1, description="Shell command to run inside the workspace."
    )
    cwd: str | None = Field(
        default=None, description="Optional subdirectory inside the workspace."
    )
    timeout: float = Field(
        default=120.0, gt=0, description="Timeout in seconds (default 120)."
    )


def _format_command_result(
    result: CommandResult,
    max_output_chars: int,
    *,
    spill_dir: Path | None = None,
) -> str:
    parts = [f"exit_code: {result.exit_code}"]
    if result.timed_out:
        parts.append("timed_out: true")
    if result.stdout:
        parts.append(f"stdout:\n{result.stdout.rstrip()}")
    if result.stderr:
        parts.append(f"stderr:\n{result.stderr.rstrip()}")
    if not result.stdout and not result.stderr and not result.timed_out:
        parts.append("(no output)")
    return truncate_head_tail(
        "\n".join(parts),
        max_output_chars,
        spill_dir=spill_dir,
        label="shell",
    )


def make_shell_tool(
    runtime: Runtime,
    *,
    max_timeout: float | None = None,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: ShellArgs) -> ToolOutput:
        effective_timeout = (
            min(args.timeout, max_timeout) if max_timeout is not None else args.timeout
        )
        result = await runtime.execute(
            args.command,
            timeout=effective_timeout,
            cwd=args.cwd,
        )
        return ToolOutput(
            _format_command_result(
                result,
                max_output_chars,
                spill_dir=spill_dir,
            ),
            ToolDetails(
                exit_code=result.exit_code,
                timed_out=result.timed_out,
                stderr_preview=result.stderr.strip()[:200],
            ),
        )

    return Tool(
        name="shell",
        description=(
            "Execute a shell command in the workspace and return its exit code, "
            "stdout, and stderr."
        ),
        args_model=ShellArgs,
        handler=_handle,
        # LocalRuntime enforces each command's exact process-group timeout;
        # only cap at the Tool wrapper when max_timeout is explicitly configured.
        timeout=(max_timeout + 5.0) if max_timeout is not None else None,
        no_timeout=max_timeout is None,
    )


def create_builtin_tools(
    runtime: Runtime,
    *,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    shell_max_timeout: float | None = None,
    spill_dir: Path | None = None,
    include_web_fetch: bool = True,
    web_transport: httpx.AsyncBaseTransport | None = None,
    allow_private_web_hosts: bool = False,
    on_todos_update: Callable[[list[TodoItem]], None] | None = None,
    question_handler: QuestionHandler | None = None,
) -> list[Tool]:
    """Build the default coding toolset bound to ``runtime``."""
    tools: list[Tool] = [
        make_read_file_tool(
            runtime, max_output_chars=max_output_chars, spill_dir=spill_dir
        ),
        make_write_file_tool(runtime),
        make_edit_file_tool(
            runtime, max_output_chars=max_output_chars, spill_dir=spill_dir
        ),
        make_list_dir_tool(
            runtime, max_output_chars=max_output_chars, spill_dir=spill_dir
        ),
        make_glob_tool(runtime, max_output_chars=max_output_chars, spill_dir=spill_dir),
        make_grep_tool(runtime, max_output_chars=max_output_chars, spill_dir=spill_dir),
        make_delete_file_tool(runtime),
        make_move_file_tool(runtime),
        make_shell_tool(
            runtime,
            max_timeout=shell_max_timeout,
            max_output_chars=max_output_chars,
            spill_dir=spill_dir,
        ),
        make_todo_write_tool(on_update=on_todos_update),
    ]
    if include_web_fetch:
        tools.append(
            make_web_fetch_tool(
                max_output_chars=max_output_chars,
                spill_dir=spill_dir,
                transport=web_transport,
                allow_private_hosts=allow_private_web_hosts,
            )
        )
    if question_handler is not None:
        tools.append(make_ask_user_tool(question_handler))
    return tools


def register_builtin_tools(
    registry: ToolRegistry,
    runtime: Runtime,
    *,
    overwrite: bool = False,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    shell_max_timeout: float | None = None,
    spill_dir: Path | None = None,
    include_web_fetch: bool = True,
    web_transport: httpx.AsyncBaseTransport | None = None,
    allow_private_web_hosts: bool = False,
    on_todos_update: Callable[[list[TodoItem]], None] | None = None,
    question_handler: QuestionHandler | None = None,
) -> ToolRegistry:
    """Register all built-in coding tools on ``registry`` and return it."""
    for tool in create_builtin_tools(
        runtime,
        max_output_chars=max_output_chars,
        shell_max_timeout=shell_max_timeout,
        spill_dir=spill_dir,
        include_web_fetch=include_web_fetch,
        web_transport=web_transport,
        allow_private_web_hosts=allow_private_web_hosts,
        on_todos_update=on_todos_update,
        question_handler=question_handler,
    ):
        registry.register(tool, overwrite=overwrite)
    return registry
