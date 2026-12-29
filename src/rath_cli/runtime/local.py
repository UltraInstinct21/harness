import asyncio
import errno
import fnmatch
import os
import re
import shutil
import signal
import stat
import tempfile
from pathlib import Path, PurePosixPath

from rath_cli.runtime.base import (
    CommandResult,
    DirEntry,
    GlobResult,
    GrepMatch,
    GrepResult,
    ListDirResult,
    reviewed_write,
)

_BINARY_SNIFF_BYTES = 8192
_KILL_GRACE_SECONDS = 1.0
_GREP_MAX_LINE_CHARS = 200
_DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
        ".tox",
        ".next",
        "target",
    }
)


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


def _clip_line(line: str, max_chars: int = _GREP_MAX_LINE_CHARS) -> str:
    cleaned = line.rstrip("\r\n")
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3] + "..."


def _matches_file_glob(rel_posix: str, name: str, glob_pattern: str) -> bool:
    if "/" not in glob_pattern:
        return fnmatch.fnmatch(name, glob_pattern)
    return PurePosixPath(rel_posix).full_match(glob_pattern)


def _validate_glob_pattern(pattern: str) -> str:
    cleaned = pattern.strip()
    if not cleaned:
        raise ValueError("Glob pattern must not be empty.")
    if cleaned.startswith("/") or ".." in PurePosixPath(cleaned).parts:
        raise ValueError(f"Invalid workspace glob pattern: {pattern!r}")
    return cleaned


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
        max_file_bytes: int = 2 * 1024 * 1024,  # 2 MiB default read guard
        max_output_bytes: int = 256 * 1024,  # 256 KiB per stdout/stderr stream
        allow_outside_workspace: bool = False,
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
        self._allow_outside_workspace = allow_outside_workspace

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root

    def resolve_path(self, path: str | Path) -> Path:
        """Resolve a path and enforce workspace confinement unless opted out."""
        if not str(path).strip():
            raise ValueError("Path must not be empty.")
        target = (self._workspace_root / path).resolve()
        if not self._allow_outside_workspace and not target.is_relative_to(
            self._workspace_root
        ):
            raise PermissionError(f"Path escapes workspace: {path!r}")
        return target

    def _rel_posix(self, path: Path) -> str:
        if path.is_relative_to(self._workspace_root):
            return path.relative_to(self._workspace_root).as_posix()
        return path.as_posix()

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

            review = reviewed_write.get()
            if review is not None:
                expected_path, original = review
                if target != expected_path or (
                    target.exists()
                    if original is None
                    else not target.exists() or self._read_file_sync(path) != original
                ):
                    raise ValueError(
                        "File changed after review. Request a fresh approval."
                    )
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

    # --- Directory Listing, Glob, and Grep ---

    def _list_dir_sync(
        self,
        path: str,
        *,
        depth: int,
        include_hidden: bool,
        max_entries: int,
    ) -> ListDirResult:
        if depth < 1:
            raise ValueError("depth must be at least 1")
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")

        root_dir = self.resolve_path(path)
        if not root_dir.exists():
            raise FileNotFoundError(f"Directory not found: {path}")
        if not root_dir.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {path}")

        entries: list[DirEntry] = []
        truncated = False

        def _walk(current: Path, level: int) -> None:
            nonlocal truncated
            try:
                raw_children = list(os.scandir(current))
            except OSError:
                return

            filtered: list[tuple[os.DirEntry[str], bool]] = []
            for entry in raw_children:
                name = entry.name
                if name == ".git":
                    continue
                if not include_hidden and (
                    name.startswith(".") or name in _DEFAULT_IGNORED_DIRS
                ):
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                filtered.append((entry, is_dir))

            filtered.sort(
                key=lambda item: (not item[1], item[0].name.lower(), item[0].name)
            )

            for entry, is_dir in filtered:
                if len(entries) >= max_entries:
                    truncated = True
                    return

                entry_path = Path(entry.path)
                size: int | None = None
                if not is_dir:
                    try:
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        size = None

                entries.append(
                    DirEntry(
                        name=entry.name,
                        path=self._rel_posix(entry_path),
                        is_dir=is_dir,
                        size=size,
                        depth=level,
                    )
                )
                if is_dir and level + 1 < depth:
                    _walk(entry_path, level + 1)
                    if truncated:
                        return

        _walk(root_dir, 0)
        return ListDirResult(entries=tuple(entries), truncated=truncated)

    async def list_dir(
        self,
        path: str = ".",
        *,
        depth: int = 1,
        include_hidden: bool = False,
        max_entries: int = 200,
    ) -> ListDirResult:
        return await asyncio.to_thread(
            self._list_dir_sync,
            path,
            depth=depth,
            include_hidden=include_hidden,
            max_entries=max_entries,
        )

    def _walk_files_sync(
        self,
        base_dir: Path,
        *,
        include_hidden: bool,
    ) -> list[tuple[Path, str]]:
        """Yield non-ignored regular files under ``base_dir`` using pruned scandir."""
        results: list[tuple[Path, str]] = []
        stack: list[tuple[Path, str]] = [(base_dir, "")]
        while stack:
            current, prefix = stack.pop()
            try:
                children = list(os.scandir(current))
            except OSError:
                continue
            dirs: list[tuple[Path, str]] = []
            files: list[tuple[Path, str]] = []
            for entry in children:
                name = entry.name
                if name == ".git":
                    continue
                if not include_hidden and (
                    name.startswith(".") or name in _DEFAULT_IGNORED_DIRS
                ):
                    continue
                rel = f"{prefix}/{name}" if prefix else name
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    dirs.append((Path(entry.path), rel))
                else:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            files.append((Path(entry.path), rel))
                    except OSError:
                        continue
            files.sort(key=lambda item: item[1])
            results.extend(files)
            dirs.sort(key=lambda item: item[1], reverse=True)
            stack.extend(dirs)
        return results

    def _glob_python_sync(
        self,
        base_dir: Path,
        pattern: str,
        *,
        include_hidden: bool,
        max_results: int,
    ) -> GlobResult:
        candidate_cap = max(max_results * 10, 2000)
        matched: list[tuple[int, str]] = []
        truncated = False

        stack: list[tuple[Path, str]] = [(base_dir, "")]
        while stack:
            current, prefix = stack.pop()
            try:
                children = list(os.scandir(current))
            except OSError:
                continue
            dirs: list[tuple[Path, str]] = []
            for entry in children:
                name = entry.name
                if name == ".git":
                    continue
                if not include_hidden and (
                    name.startswith(".") or name in _DEFAULT_IGNORED_DIRS
                ):
                    continue
                rel = f"{prefix}/{name}" if prefix else name
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    dirs.append((Path(entry.path), rel))
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if PurePosixPath(rel).full_match(pattern):
                    try:
                        mtime = entry.stat(follow_symlinks=False).st_mtime_ns
                    except OSError:
                        mtime = 0
                    ws_rel = self._rel_posix(Path(entry.path))
                    matched.append((mtime, ws_rel))
                    if len(matched) >= candidate_cap:
                        truncated = True
                        break
            if truncated:
                break
            dirs.sort(key=lambda item: item[1], reverse=True)
            stack.extend(dirs)

        matched.sort(key=lambda item: (-item[0], item[1]))
        if len(matched) > max_results:
            truncated = True
            matched = matched[:max_results]
        return GlobResult(
            paths=tuple(path for _, path in matched),
            truncated=truncated,
        )

    async def _glob_rg(
        self,
        rg_bin: str,
        base_dir: Path,
        pattern: str,
        *,
        include_hidden: bool,
        max_results: int,
    ) -> GlobResult:
        argv = [
            rg_bin,
            "--files",
            "--color=never",
            "--no-messages",
            "--no-require-git",
            "--glob",
            "!.git",
        ]
        for directory in sorted(_DEFAULT_IGNORED_DIRS):
            argv.extend(["--glob", f"!{directory}/"])
        if include_hidden:
            argv.append("--hidden")

        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(base_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        candidate_cap = max(max_results * 10, 2000)
        matched: list[tuple[int, str]] = []
        truncated = False
        try:
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                rel = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not rel:
                    continue
                rel_posix = rel.replace("\\", "/")
                if PurePosixPath(rel_posix).full_match(pattern):
                    full = base_dir / rel_posix
                    try:
                        mtime = full.stat().st_mtime_ns
                    except OSError:
                        mtime = 0
                    matched.append((mtime, self._rel_posix(full)))
                    if len(matched) >= candidate_cap:
                        truncated = True
                        await _terminate_process_group(proc)
                        break
            if proc.returncode is None:
                await proc.wait()
        except asyncio.CancelledError:
            await _terminate_process_group(proc)
            raise

        matched.sort(key=lambda item: (-item[0], item[1]))
        if len(matched) > max_results:
            truncated = True
            matched = matched[:max_results]
        return GlobResult(
            paths=tuple(path for _, path in matched),
            truncated=truncated,
        )

    async def glob(
        self,
        pattern: str,
        *,
        path: str = ".",
        include_hidden: bool = False,
        max_results: int = 200,
    ) -> GlobResult:
        cleaned = _validate_glob_pattern(pattern)
        if max_results < 1:
            raise ValueError("max_results must be at least 1")

        base_dir = self.resolve_path(path)
        if not base_dir.exists():
            raise FileNotFoundError(f"Directory not found: {path}")
        if not base_dir.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {path}")

        rg_bin = shutil.which("rg")
        if rg_bin is not None:
            return await self._glob_rg(
                rg_bin,
                base_dir,
                cleaned,
                include_hidden=include_hidden,
                max_results=max_results,
            )
        return await asyncio.to_thread(
            self._glob_python_sync,
            base_dir,
            cleaned,
            include_hidden=include_hidden,
            max_results=max_results,
        )

    def _grep_python_sync(
        self,
        target: Path,
        compiled: re.Pattern[str],
        *,
        glob_pattern: str | None,
        files_only: bool,
        max_results: int,
    ) -> GrepResult:
        matches: list[GrepMatch] = []
        truncated = False

        if target.is_file():
            files = [(target, target.name)]
        else:
            files = self._walk_files_sync(target, include_hidden=False)

        for file_path, rel_from_base in files:
            if glob_pattern is not None and not _matches_file_glob(
                rel_from_base, file_path.name, glob_pattern
            ):
                continue
            try:
                size = file_path.stat().st_size
                if size > self._max_file_bytes:
                    continue
                raw = file_path.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:_BINARY_SNIFF_BYTES]:
                continue

            text = raw.decode("utf-8", errors="replace")
            ws_rel = self._rel_posix(file_path)

            if files_only:
                if compiled.search(text):
                    if len(matches) >= max_results:
                        truncated = True
                        break
                    matches.append(GrepMatch(path=ws_rel))
                continue

            for line_no, line in enumerate(text.splitlines(), start=1):
                if compiled.search(line):
                    if len(matches) >= max_results:
                        truncated = True
                        break
                    matches.append(
                        GrepMatch(
                            path=ws_rel,
                            line_number=line_no,
                            line=_clip_line(line),
                        )
                    )
            if truncated:
                break

        return GrepResult(matches=tuple(matches), truncated=truncated)

    async def _grep_rg(
        self,
        rg_bin: str,
        target: Path,
        pattern: str,
        *,
        glob_pattern: str | None,
        case_sensitive: bool,
        literal: bool,
        files_only: bool,
        max_results: int,
    ) -> GrepResult:
        argv = [
            rg_bin,
            "--color=never",
            "--no-messages",
            "--no-require-git",
            "--with-filename",
            "--null",
            "--max-filesize",
            str(self._max_file_bytes),
            "--glob",
            "!.git",
        ]
        if files_only:
            argv.append("--files-with-matches")
        else:
            argv.extend(
                [
                    "--no-heading",
                    "--line-number",
                    "--max-columns",
                    str(_GREP_MAX_LINE_CHARS),
                    "--max-columns-preview",
                ]
            )
        if literal:
            argv.append("--fixed-strings")
        if not case_sensitive:
            argv.append("--ignore-case")
        if glob_pattern is not None:
            argv.extend(["--glob", glob_pattern])
        for directory in sorted(_DEFAULT_IGNORED_DIRS):
            argv.extend(["--glob", f"!{directory}/"])
        argv.extend(["--sort", "path", "--", pattern, str(target)])

        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(self._workspace_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        matches: list[GrepMatch] = []
        truncated = False
        try:
            assert proc.stdout is not None
            if files_only:
                data = await proc.stdout.read()
                for raw_path in data.split(b"\x00"):
                    if not raw_path:
                        continue
                    if len(matches) >= max_results:
                        truncated = True
                        break
                    p = Path(raw_path.decode("utf-8", errors="replace")).resolve()
                    if self._allow_outside_workspace or p.is_relative_to(self._workspace_root):
                        matches.append(GrepMatch(path=self._rel_posix(p)))
            else:
                while True:
                    raw_line = await proc.stdout.readline()
                    if not raw_line:
                        break
                    decoded = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if "\x00" not in decoded:
                        continue
                    file_part, rest = decoded.split("\x00", 1)
                    if ":" not in rest:
                        continue
                    line_no_str, line_text = rest.split(":", 1)
                    try:
                        line_no = int(line_no_str)
                    except ValueError:
                        continue
                    p = Path(file_part).resolve()
                    if not self._allow_outside_workspace and not p.is_relative_to(self._workspace_root):
                        continue
                    if len(matches) >= max_results:
                        truncated = True
                        await _terminate_process_group(proc)
                        break
                    matches.append(
                        GrepMatch(
                            path=self._rel_posix(p),
                            line_number=line_no,
                            line=_clip_line(line_text),
                        )
                    )
            if proc.returncode is None:
                await proc.wait()
            if not truncated and proc.returncode == 2 and proc.stderr is not None:
                err_msg = (await proc.stderr.read()).decode("utf-8", errors="replace")
                raise ValueError(f"grep failed: {err_msg.strip()}")
        except asyncio.CancelledError:
            await _terminate_process_group(proc)
            raise

        return GrepResult(matches=tuple(matches), truncated=truncated)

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
        if not pattern:
            raise ValueError("Search pattern must not be empty.")
        if max_results < 1:
            raise ValueError("max_results must be at least 1")

        cleaned_glob = _validate_glob_pattern(glob) if glob is not None else None
        target = self.resolve_path(path)
        if not target.exists():
            raise FileNotFoundError(f"Path not found: {path}")

        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            compiled = re.compile(re.escape(pattern) if literal else pattern, flags)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression {pattern!r}: {exc}") from exc

        rg_bin = shutil.which("rg")
        if rg_bin is not None:
            return await self._grep_rg(
                rg_bin,
                target,
                pattern,
                glob_pattern=cleaned_glob,
                case_sensitive=case_sensitive,
                literal=literal,
                files_only=files_only,
                max_results=max_results,
            )
        return await asyncio.to_thread(
            self._grep_python_sync,
            target,
            compiled,
            glob_pattern=cleaned_glob,
            files_only=files_only,
            max_results=max_results,
        )

    # --- Delete & Move Operations ---

    def _delete_file_sync(self, path: str, *, recursive: bool = False) -> None:
        if not str(path).strip():
            raise ValueError("Path must not be empty.")

        # Verify resolved target stays within workspace (blocks escaping paths & symlinks)
        resolved = self.resolve_path(path)
        if resolved == self._workspace_root:
            raise ValueError("Cannot delete workspace root directory.")
        if resolved == resolved.parent:
            raise ValueError("Cannot delete filesystem root directory.")

        raw = self._workspace_root / path
        parent = raw.parent.resolve()
        if not self._allow_outside_workspace and not parent.is_relative_to(
            self._workspace_root
        ):
            raise PermissionError(f"Path escapes workspace: {path!r}")

        # Unlink in-workspace symlink directly without deleting its target
        if raw.is_symlink():
            raw.unlink()
            return

        if not resolved.exists():
            raise FileNotFoundError(f"Path not found: {path}")

        if resolved.is_dir():
            if recursive:
                shutil.rmtree(resolved)
                return
            try:
                resolved.rmdir()
            except OSError as exc:
                if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                    raise IsADirectoryError(
                        f"Directory {path!r} is not empty; pass recursive=True to delete it."
                    ) from exc
                raise
            return

        resolved.unlink()

    async def delete_file(self, path: str, *, recursive: bool = False) -> None:
        await asyncio.to_thread(self._delete_file_sync, path, recursive=recursive)

    def _move_file_sync(
        self,
        source: str,
        destination: str,
        *,
        overwrite: bool = False,
    ) -> None:
        src = self.resolve_path(source)
        dst = self.resolve_path(destination)

        if src == self._workspace_root:
            raise ValueError("Cannot move workspace root directory.")
        if dst == self._workspace_root:
            raise ValueError("Cannot overwrite workspace root directory.")
        if not src.exists():
            raise FileNotFoundError(f"Source path not found: {source}")
        if src == dst:
            raise ValueError("Source and destination paths are identical.")
        if src.is_dir() and dst.is_relative_to(src):
            raise ValueError(
                f"Cannot move directory {source!r} into its own subtree {destination!r}."
            )

        if dst.exists():
            if not overwrite:
                raise FileExistsError(
                    f"Destination already exists: {destination} (set overwrite=True to replace)."
                )
            if dst.is_dir() and not src.is_dir():
                raise IsADirectoryError(
                    f"Cannot overwrite directory {destination!r} with a file."
                )
            if src.is_dir() and not dst.is_dir():
                raise NotADirectoryError(
                    f"Cannot overwrite file {destination!r} with a directory."
                )
            if dst.is_dir():
                shutil.rmtree(dst)

        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(src, dst)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            shutil.move(str(src), str(dst))

    async def move_file(
        self,
        source: str,
        destination: str,
        *,
        overwrite: bool = False,
    ) -> None:
        await asyncio.to_thread(
            self._move_file_sync, source, destination, overwrite=overwrite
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
        work_dir = self._workspace_root if cwd is None else self.resolve_path(cwd)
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
