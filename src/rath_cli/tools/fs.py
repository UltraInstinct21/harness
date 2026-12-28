"""Workspace filesystem discovery and mutation tools (list_dir, glob, grep, delete_file, move_file)."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from rath_cli.runtime.base import Runtime
from rath_cli.tools.base import DEFAULT_MAX_OUTPUT_CHARS, Tool, truncate_head_tail


def _format_size(size: int | None) -> str:
    if size is None:
        return ""
    if size < 1024:
        return f" ({size} B)"
    if size < 1024 * 1024:
        return f" ({size / 1024:.1f} KB)"
    return f" ({size / (1024 * 1024):.1f} MB)"


class ListDirArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        default=".", min_length=1, description="Relative directory inside workspace."
    )
    depth: int = Field(
        default=1, ge=1, le=4, description="Recursion depth (1-4)."
    )
    include_hidden: bool = Field(
        default=False, description="Include dotfiles and ignored directories."
    )
    max_entries: int = Field(
        default=200, ge=1, le=500, description="Maximum entries to return."
    )


def make_list_dir_tool(
    runtime: Runtime,
    *,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: ListDirArgs) -> str:
        result = await runtime.list_dir(
            args.path,
            depth=args.depth,
            include_hidden=args.include_hidden,
            max_entries=args.max_entries,
        )
        if not result.entries:
            return f"{args.path} (empty directory)"

        lines = [f"{args.path}:"]
        for entry in result.entries:
            indent = "  " * entry.depth
            if entry.is_dir:
                lines.append(f"{indent}{entry.name}/")
            else:
                lines.append(f"{indent}{entry.name}{_format_size(entry.size)}")

        if result.truncated:
            lines.append(f"... (truncated at {args.max_entries} entries)")

        return truncate_head_tail(
            "\n".join(lines),
            max_output_chars,
            spill_dir=spill_dir,
            label="list_dir",
        )

    return Tool(
        name="list_dir",
        description="List files and subdirectories in the workspace.",
        args_model=ListDirArgs,
        handler=_handle,
    )


class GlobArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(
        min_length=1, description="Glob pattern (e.g. '**/*.py', 'src/**/*.ts')."
    )
    path: str = Field(
        default=".", min_length=1, description="Base directory inside workspace."
    )
    include_hidden: bool = Field(
        default=False, description="Include hidden files and ignored directories."
    )
    max_results: int = Field(
        default=200, ge=1, le=500, description="Maximum file paths to return."
    )


def make_glob_tool(
    runtime: Runtime,
    *,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: GlobArgs) -> str:
        result = await runtime.glob(
            args.pattern,
            path=args.path,
            include_hidden=args.include_hidden,
            max_results=args.max_results,
        )
        if not result.paths:
            return f"No files matched {args.pattern!r} in {args.path!r}."

        lines = list(result.paths)
        if result.truncated:
            lines.append(
                f"... (truncated at {args.max_results} results; narrow your pattern)"
            )
        return truncate_head_tail(
            "\n".join(lines),
            max_output_chars,
            spill_dir=spill_dir,
            label="glob",
        )

    return Tool(
        name="glob",
        description="Find workspace files matching a glob pattern, newest first.",
        args_model=GlobArgs,
        handler=_handle,
    )


class GrepArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(min_length=1, description="Regex or literal search pattern.")
    path: str = Field(
        default=".", min_length=1, description="File or directory inside workspace."
    )
    glob: str | None = Field(
        default=None, description="Optional file filter (e.g. '*.py')."
    )
    case_sensitive: bool = Field(default=True, description="Case-sensitive match.")
    literal: bool = Field(
        default=False, description="Treat pattern as literal text instead of regex."
    )
    files_only: bool = Field(
        default=False, description="Return only matching file paths."
    )
    max_results: int = Field(
        default=100, ge=1, le=300, description="Maximum matches to return."
    )


def make_grep_tool(
    runtime: Runtime,
    *,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
) -> Tool:
    async def _handle(args: GrepArgs) -> str:
        result = await runtime.grep(
            args.pattern,
            path=args.path,
            glob=args.glob,
            case_sensitive=args.case_sensitive,
            literal=args.literal,
            files_only=args.files_only,
            max_results=args.max_results,
        )
        if not result.matches:
            return f"No matches for {args.pattern!r} in {args.path!r}."

        lines: list[str] = []
        for match in result.matches:
            if args.files_only or match.line_number is None:
                lines.append(match.path)
            else:
                lines.append(f"{match.path}:{match.line_number}:{match.line}")

        if result.truncated:
            lines.append(
                f"... (truncated at {args.max_results} matches; narrow path or pattern)"
            )
        return truncate_head_tail(
            "\n".join(lines),
            max_output_chars,
            spill_dir=spill_dir,
            label="grep",
        )

    return Tool(
        name="grep",
        description="Search workspace file contents by regex or literal pattern.",
        args_model=GrepArgs,
        handler=_handle,
    )


class DeleteFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, description="Relative path to delete.")
    recursive: bool = Field(
        default=False, description="Required to delete a non-empty directory."
    )


def make_delete_file_tool(runtime: Runtime) -> Tool:
    async def _handle(args: DeleteFileArgs) -> str:
        await runtime.delete_file(args.path, recursive=args.recursive)
        return f"Deleted {args.path}"

    return Tool(
        name="delete_file",
        description="Delete a file or directory inside the workspace.",
        args_model=DeleteFileArgs,
        handler=_handle,
    )


class MoveFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, description="Existing relative path to move.")
    destination: str = Field(min_length=1, description="Target relative path.")
    overwrite: bool = Field(
        default=False, description="Replace destination if it already exists."
    )


def make_move_file_tool(runtime: Runtime) -> Tool:
    async def _handle(args: MoveFileArgs) -> str:
        await runtime.move_file(
            args.source,
            args.destination,
            overwrite=args.overwrite,
        )
        return f"Moved {args.source} -> {args.destination}"

    return Tool(
        name="move_file",
        description="Move or rename a file or directory inside the workspace.",
        args_model=MoveFileArgs,
        handler=_handle,
    )
