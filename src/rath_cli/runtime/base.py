from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

# Approval and execution run in one context, including asyncio.to_thread workers.
reviewed_write: ContextVar[tuple[Path, str | None] | None] = ContextVar(
    "reviewed_write", default=None
)


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Structured result from executing a shell command."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


@dataclass(frozen=True, slots=True)
class DirEntry:
    """Single entry returned by ``Runtime.list_dir``."""

    name: str
    path: str
    is_dir: bool
    size: int | None = None
    depth: int = 0


@dataclass(frozen=True, slots=True)
class ListDirResult:
    """Structured directory listing result."""

    entries: tuple[DirEntry, ...]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class GlobResult:
    """Structured file-discovery result."""

    paths: tuple[str, ...]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class GrepMatch:
    """Single content match returned by ``Runtime.grep``."""

    path: str
    line_number: int | None = None
    line: str = ""


@dataclass(frozen=True, slots=True)
class GrepResult:
    """Structured content-search result."""

    matches: tuple[GrepMatch, ...]
    truncated: bool = False


@runtime_checkable
class Runtime(Protocol):
    """Execution environment interface (local filesystem, Docker, remote, or fake)."""

    @property
    def workspace_root(self) -> Path:
        """Resolved root directory of the workspace."""
        ...

    async def read_file(self, path: str) -> str:
        """Read a UTF-8 text file inside the workspace."""
        ...

    async def write_file(
        self,
        path: str,
        content: str,
        *,
        create_parents: bool = True,
    ) -> None:
        """Atomically write UTF-8 text to a file inside the workspace."""
        ...

    async def list_dir(
        self,
        path: str = ".",
        *,
        depth: int = 1,
        include_hidden: bool = False,
        max_entries: int = 200,
    ) -> ListDirResult:
        """List files and subdirectories inside the workspace."""
        ...

    async def glob(
        self,
        pattern: str,
        *,
        path: str = ".",
        include_hidden: bool = False,
        max_results: int = 200,
    ) -> GlobResult:
        """Find workspace files matching a POSIX glob pattern."""
        ...

    async def grep(
        self,
        pattern: str,
        *,
        path: str = ".",
        glob: str | None = None,
        case_sensitive: bool = True,
        literal: bool = False,
        files_only: bool = False,
        max_results: int = 100,
    ) -> GrepResult:
        """Search UTF-8 workspace files for regex or literal matches."""
        ...

    async def delete_file(
        self,
        path: str,
        *,
        recursive: bool = False,
    ) -> None:
        """Delete a file or directory inside the workspace."""
        ...

    async def move_file(
        self,
        source: str,
        destination: str,
        *,
        overwrite: bool = False,
    ) -> None:
        """Move or rename a file or directory inside the workspace."""
        ...

    async def execute(
        self,
        command: str,
        *,
        timeout: float = 30.0,
        cwd: str | None = None,
    ) -> CommandResult:
        """Run a shell command inside the workspace with timeout and cleanup."""
        ...
