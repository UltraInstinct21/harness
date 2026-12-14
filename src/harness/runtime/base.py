from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Structured result from executing a shell command."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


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

    async def execute(
        self,
        command: str,
        *,
        timeout: float = 30.0,
        cwd: str | None = None,
    ) -> CommandResult:
        """Run a shell command inside the workspace with timeout and cleanup."""
        ...