import difflib
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from harness.runtime.base import CommandResult, Runtime
from harness.tools.base import Tool
from harness.tools.registry import ToolRegistry

_DEFAULT_MAX_OUTPUT_CHARS = 16_000


def truncate_head_tail(
    text: str,
    max_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    *,
    spill_dir: Path | None = None,
    label: str = "output",
) -> str:
    """Keep the head (~60%) and tail (~40%) of oversized output with a clear marker.

    When ``spill_dir`` is provided and truncation occurs, the full untruncated
    text is written to a file inside ``spill_dir`` and its path is included in
    the truncation marker.
    """
    if len(text) <= max_chars:
        return text

    saved_note = ""
    if spill_dir is not None:
        spill_dir.mkdir(parents=True, exist_ok=True)
        spill_path = spill_dir / f"{label}-{uuid4().hex[:8]}.txt"
        spill_path.write_text(text, encoding="utf-8")
        saved_note = f"; full output saved to {spill_path}"

    head_chars = int(max_chars * 0.6)
    tail_chars = max_chars - head_chars
    omitted = len(text) - max_chars
    marker = f"\n... [truncated {omitted} chars{saved_note}] ...\n"

    if tail_chars <= 0:
        return text[:max_chars] + marker
    return text[:head_chars] + marker + text[-tail_chars:]


class ReadFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, description="Relative path to the file inside the workspace.")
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
        end = min(args.end_line, total_lines) if args.end_line is not None else total_lines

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

    path: str = Field(min_length=1, description="Relative path to write inside the workspace.")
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


class EditFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, description="Relative path to the file to edit.")
    old_text: str = Field(min_length=1, description="Exact text snippet to find and replace.")
    new_text: str = Field(description="Replacement text (may be empty to delete old_text).")
    replace_all: bool = Field(
        default=False,
        description="Replace every occurrence. If False, fails when old_text matches more than once.",
    )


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
    return "".join(diff_lines)


def make_edit_file_tool(
    runtime: Runtime,
    *,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: EditFileArgs) -> str:
        original = await runtime.read_file(args.path)
        updated, replacements = _apply_edit(
            original,
            args.old_text,
            args.new_text,
            replace_all=args.replace_all,
            path=args.path,
        )
        await runtime.write_file(args.path, updated, create_parents=False)

        diff = _build_unified_diff(args.path, original, updated)
        summary = f"Applied {replacements} replacement(s) in {args.path}:\n{diff}"
        return truncate_head_tail(
            summary,
            max_output_chars,
            spill_dir=spill_dir,
            label="edit_file",
        )

    return Tool(
        name="edit_file",
        description=(
            "Edit an existing workspace file using exact text replacement. "
            "Fails if old_text is missing or ambiguous (unless replace_all=True). "
            "Returns a unified diff summary."
        ),
        args_model=EditFileArgs,
        handler=_handle,
    )


class ShellArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1, description="Shell command to run inside the workspace.")
    cwd: str | None = Field(
        default=None, description="Optional subdirectory inside the workspace."
    )
    timeout: float = Field(
        default=30.0, gt=0, le=300.0, description="Timeout in seconds (max 300)."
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
    max_timeout: float = 300.0,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: ShellArgs) -> str:
        effective_timeout = min(args.timeout, max_timeout)
        result = await runtime.execute(
            args.command,
            timeout=effective_timeout,
            cwd=args.cwd,
        )
        return _format_command_result(
            result,
            max_output_chars,
            spill_dir=spill_dir,
        )

    return Tool(
        name="shell",
        description=(
            "Execute a shell command in the workspace and return its exit code, "
            "stdout, and stderr."
        ),
        args_model=ShellArgs,
        handler=_handle,
        # Buffer above max_timeout so LocalRuntime handles process-group timeout first
        timeout=max_timeout + 5.0,
    )


def create_builtin_tools(
    runtime: Runtime,
    *,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    shell_max_timeout: float = 300.0,
    spill_dir: Path | None = None,
) -> list[Tool]:
    """Build the default coding toolset bound to ``runtime``."""
    return [
        make_read_file_tool(
            runtime, max_output_chars=max_output_chars, spill_dir=spill_dir
        ),
        make_write_file_tool(runtime),
        make_edit_file_tool(
            runtime, max_output_chars=max_output_chars, spill_dir=spill_dir
        ),
        make_shell_tool(
            runtime,
            max_timeout=shell_max_timeout,
            max_output_chars=max_output_chars,
            spill_dir=spill_dir,
        ),
    ]


def register_builtin_tools(
    registry: ToolRegistry,
    runtime: Runtime,
    *,
    overwrite: bool = False,
    max_output_chars: int = _DEFAULT_MAX_OUTPUT_CHARS,
    shell_max_timeout: float = 300.0,
    spill_dir: Path | None = None,
) -> ToolRegistry:
    """Register all built-in coding tools on ``registry`` and return it."""
    for tool in create_builtin_tools(
        runtime,
        max_output_chars=max_output_chars,
        shell_max_timeout=shell_max_timeout,
        spill_dir=spill_dir,
    ):
        registry.register(tool, overwrite=overwrite)
    return registry