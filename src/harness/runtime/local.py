import asyncio
import os
import signal
import stat
import tempfile
from pathlib import Path

from harness.runtime.base import CommandResult

_BINARY_SNIFF_BYTES = 8192
_KILL_GRACE_SECONDS = 1.0


def _decode_output(data: bytes | None, max_bytes: int) -> str:
    """Decode subprocess bytes safely (replacing invalid UTF-8) and cap size."""
    if not data:
        return ""
    truncated = len(data) > max_bytes
    chunk = data[:max_bytes]
    text = chunk.decode("utf-8", errors="replace")
    if truncated:
        text += "\n...[output truncated]"
    return text


async def _terminate_process_group(proc: asyncio.subprocess.Process) -> None:
    """Kill the subprocess and all its descendants cleanly, reaping the zombie."""
    if proc.returncode is not None:
        return

    # 1. Try graceful SIGTERM to the whole process group (pgid == proc.pid)
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass

    # 2. Give it a brief grace period to flush/exit
    try:
        await asyncio.wait_for(proc.wait(), timeout=_KILL_GRACE_SECONDS)
        return
    except TimeoutError:
        pass

    # 3. Still alive -> force kill the entire process group
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass

    await proc.wait()


class LocalRuntime:
    """Local OS execution runtime confined to ``workspace_root`` for file operations."""

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        max_file_bytes: int = 2 * 1024 * 1024,    # 2 MiB default read guard
        max_output_bytes: int = 256 * 1024,       # 256 KiB per stdout/stderr stream
    ) -> None:
        root = Path(workspace_root).resolve()
        if not root.exists() or not root.is_dir():
            raise ValueError(f"Workspace root must be an existing directory: {root}")
        if max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be greater than 0")
        if max_output_bytes <= 0:
            raise ValueError("max_output_bytes must be greater than 0")

        self._workspace_root = root
        self._max_file_bytes = max_file_bytes
        self._max_output_bytes = max_output_bytes

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root

    def resolve_path(self, path: str | Path) -> Path:
        """Resolve a relative (or in-workspace) path and verify it stays inside workspace_root."""
        if not str(path).strip():
            raise ValueError("Path must not be empty.")
        target = (self._workspace_root / path).resolve()
        if not target.is_relative_to(self._workspace_root):
            raise PermissionError(f"Path escapes workspace: {path!r}")
        return target

    # --- File Operations (offloaded to worker thread so event loop stays responsive) ---

    def _read_file_sync(self, path: str) -> str:
        target = self.resolve_path(path)
        if not target.exists():
            raise FileNotFoundError(f"File not found: {path}")
        if target.is_dir():
            raise IsADirectoryError(f"Path is a directory, not a file: {path}")

        size = target.stat().st_size
        if size > self._max_file_bytes:
            raise ValueError(
                f"File {path!r} is too large ({size} bytes; limit is {self._max_file_bytes} bytes)"
            )

        raw = target.read_bytes()
        if b"\x00" in raw[:_BINARY_SNIFF_BYTES]:
            raise ValueError(f"Cannot read binary file as text: {path}")

        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"File {path!r} is not valid UTF-8 text: {exc}") from exc

    async def read_file(self, path: str) -> str:
        return await asyncio.to_thread(self._read_file_sync, path)

    def _write_file_sync(
        self,
        path: str,
        content: str,
        *,
        create_parents: bool = True,
    ) -> None:
        target = self.resolve_path(path)
        if target.exists() and target.is_dir():
            raise IsADirectoryError(f"Cannot overwrite directory with file: {path}")

        parent = target.parent
        if not parent.exists():
            if create_parents:
                parent.mkdir(parents=True, exist_ok=True)
            else:
                raise FileNotFoundError(f"Parent directory does not exist: {parent}")

        # Preserve existing permissions (e.g. executable +x bit) if overwriting
        existing_mode: int | None = None
        if target.exists():
            existing_mode = stat.S_IMODE(target.stat().st_mode)

        # Write to a temp file in the SAME directory (same filesystem -> atomic os.replace)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(content)
                tmp.flush()
                os.fsync(tmp.fileno())

            if existing_mode is not None:
                os.chmod(tmp_path, existing_mode)

            os.replace(tmp_path, target)
            tmp_path = None  # moved successfully; nothing left to clean up
        finally:
            # Clean up orphaned temp file if writing or replacing failed
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    async def write_file(
        self,
        path: str,
        content: str,
        *,
        create_parents: bool = True,
    ) -> None:
        await asyncio.to_thread(
            self._write_file_sync, path, content, create_parents=create_parents
        )

    # --- Shell Execution ---

    async def execute(
        self,
        command: str,
        *,
        timeout: float = 30.0,
        cwd: str | None = None,
    ) -> CommandResult:
        if not command.strip():
            raise ValueError("Command must not be empty.")
        if timeout <= 0:
            raise ValueError("timeout must be greater than 0")

        # Resolve working directory inside workspace (defaults to workspace_root)
        work_dir = (
            self._workspace_root if cwd is None else self.resolve_path(cwd)
        )
        if not work_dir.exists() or not work_dir.is_dir():
            raise FileNotFoundError(f"Working directory does not exist: {work_dir}")

        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(work_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # new process group -> os.killpg kills grandchildren too!
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
            return CommandResult(
                exit_code=proc.returncode if proc.returncode is not None else -1,
                stdout=_decode_output(stdout_bytes, self._max_output_bytes),
                stderr=_decode_output(stderr_bytes, self._max_output_bytes),
                timed_out=False,
            )
        except TimeoutError:
            await _terminate_process_group(proc)
            return CommandResult(
                exit_code=-1,
                stdout="",
                stderr=f"Command timed out after {timeout}s.",
                timed_out=True,
            )
        except asyncio.CancelledError:
            # Cleanly kill child tree before letting CancelledError propagate!
            await _terminate_process_group(proc)
            raise