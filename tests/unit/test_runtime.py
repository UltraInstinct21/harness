import asyncio
import os
import stat
import sys
from pathlib import Path

import pytest

from rath_cli.runtime import LocalRuntime, Runtime


def test_local_runtime_satisfies_protocol_and_validates_init(tmp_path: Path) -> None:
    rt = LocalRuntime(tmp_path)
    assert isinstance(rt, Runtime)
    assert rt.workspace_root == tmp_path.resolve()

    with pytest.raises(ValueError, match="existing directory"):
        LocalRuntime(tmp_path / "does-not-exist")

    with pytest.raises(ValueError, match="max_file_bytes"):
        LocalRuntime(tmp_path, max_file_bytes=0)

    with pytest.raises(ValueError, match="max_output_bytes"):
        LocalRuntime(tmp_path, max_output_bytes=0)


async def test_write_and_read_file_and_permission_preservation(tmp_path: Path) -> None:
    rt = LocalRuntime(tmp_path)

    await rt.write_file("nested/script.sh", "#!/bin/sh\necho hi\n")
    assert await rt.read_file("nested/script.sh") == "#!/bin/sh\necho hi\n"

    # Mark executable and verify atomic overwrite preserves 0o755 mode
    script = tmp_path / "nested/script.sh"
    os.chmod(script, 0o755)
    await rt.write_file("nested/script.sh", "#!/bin/sh\necho updated\n")
    assert stat.S_IMODE(script.stat().st_mode) == 0o755
    assert await rt.read_file("nested/script.sh") == "#!/bin/sh\necho updated\n"

    # create_parents=False rejects missing parent
    with pytest.raises(FileNotFoundError):
        await rt.write_file("missing/dir/file.txt", "x", create_parents=False)


async def test_read_file_errors_missing_dir_binary_utf8_and_size(tmp_path: Path) -> None:
    rt = LocalRuntime(tmp_path, max_file_bytes=32)

    with pytest.raises(FileNotFoundError):
        await rt.read_file("nope.txt")

    (tmp_path / "subdir").mkdir()
    with pytest.raises(IsADirectoryError):
        await rt.read_file("subdir")

    with pytest.raises(IsADirectoryError):
        await rt.write_file("subdir", "content")

    (tmp_path / "bin.dat").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    with pytest.raises(ValueError, match="binary"):
        await rt.read_file("bin.dat")

    (tmp_path / "bad_utf8.txt").write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ValueError, match="UTF-8"):
        await rt.read_file("bad_utf8.txt")

    (tmp_path / "huge.txt").write_text("a" * 64, encoding="utf-8")
    with pytest.raises(ValueError, match="too large"):
        await rt.read_file("huge.txt")


async def test_workspace_boundaries_and_symlink_traversal(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")

    # Symlink inside workspace pointing outside
    escape_link = workspace / "escape.txt"
    escape_link.symlink_to(secret)

    rt = LocalRuntime(workspace)

    with pytest.raises(ValueError, match="empty"):
        rt.resolve_path("   ")

    with pytest.raises(PermissionError, match="escapes workspace"):
        await rt.read_file("../outside/secret.txt")

    with pytest.raises(PermissionError, match="escapes workspace"):
        await rt.read_file(str(secret))

    with pytest.raises(PermissionError, match="escapes workspace"):
        await rt.read_file("escape.txt")

    with pytest.raises(PermissionError, match="escapes workspace"):
        await rt.write_file("../outside/pwn.txt", "bad")


async def test_execute_success_failure_cwd_and_output_cap(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    rt = LocalRuntime(tmp_path)

    ok = await rt.execute("echo hello && echo warn >&2")
    assert ok.exit_code == 0
    assert ok.timed_out is False
    assert ok.stdout.strip() == "hello"
    assert ok.stderr.strip() == "warn"

    in_sub = await rt.execute("pwd", cwd="sub")
    assert Path(in_sub.stdout.strip()).resolve() == (tmp_path / "sub").resolve()

    failed = await rt.execute("echo bad >&2; exit 7")
    assert failed.exit_code == 7
    assert "bad" in failed.stderr

    # Excessive output is capped with truncation marker
    capped_rt = LocalRuntime(tmp_path, max_output_bytes=50)
    noisy = await capped_rt.execute(f'{sys.executable} -c "print(\'A\' * 200)"')
    assert noisy.exit_code == 0
    assert "[output truncated]" in noisy.stdout
    assert len(noisy.stdout) < 120

    with pytest.raises(PermissionError, match="escapes workspace"):
        await rt.execute("pwd", cwd="..")


async def test_execute_timeout_kills_process_group(tmp_path: Path) -> None:
    rt = LocalRuntime(tmp_path)
    pid_file = tmp_path / "child.pid"

    # Spawn a grandchild process and write its PID so we can verify killpg reaps it
    cmd = f"sleep 30 & echo $! > {pid_file}; wait"
    result = await rt.execute(cmd, timeout=0.2)

    assert result.timed_out is True
    assert result.exit_code == -1
    assert "timed out" in result.stderr

    if pid_file.exists():
        child_pid = int(pid_file.read_text().strip())
        # Give OS a moment to reap; kill(pid, 0) raises ProcessLookupError when dead
        await asyncio.sleep(0.05)
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


async def test_execute_cancellation_terminates_subprocess(tmp_path: Path) -> None:
    rt = LocalRuntime(tmp_path)
    pid_file = tmp_path / "cancel.pid"
    cmd = f"echo $$ > {pid_file}; exec sleep 30"

    task = asyncio.create_task(rt.execute(cmd, timeout=30.0))
    # Wait until subprocess writes its PID
    for _ in range(50):
        if pid_file.exists() and pid_file.read_text().strip():
            break
        await asyncio.sleep(0.02)
    assert pid_file.exists()
    proc_pid = int(pid_file.read_text().strip())

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    await asyncio.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(proc_pid, 0)


async def test_list_dir_depth_filtering_and_truncation(tmp_path: Path) -> None:
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("hello", encoding="utf-8")
    (tmp_path / ".secret").write_text("hidden", encoding="utf-8")
    (tmp_path / "node_modules" / "lib").mkdir(parents=True)
    (tmp_path / "node_modules" / "lib" / "a.js").write_text("", encoding="utf-8")

    rt = LocalRuntime(tmp_path)

    shallow = await rt.list_dir(".", depth=1)
    names = [e.name for e in shallow.entries]
    assert names == ["src", "README.md"]
    assert shallow.entries[0].is_dir is True
    assert shallow.entries[1].size == 5
    assert shallow.truncated is False

    deep = await rt.list_dir(".", depth=3)
    paths = [e.path for e in deep.entries]
    assert paths == ["src", "src/pkg", "src/pkg/mod.py", "README.md"]

    hidden = await rt.list_dir(".", depth=1, include_hidden=True)
    assert ".secret" in [e.name for e in hidden.entries]
    assert "node_modules" in [e.name for e in hidden.entries]

    capped = await rt.list_dir(".", depth=3, max_entries=2)
    assert len(capped.entries) == 2
    assert capped.truncated is True

    with pytest.raises(NotADirectoryError):
        await rt.list_dir("README.md")


async def test_glob_sorting_pruning_and_validation(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("a", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    older = tmp_path / "sub" / "old.py"
    newer = tmp_path / "sub" / "new.py"
    older.write_text("old", encoding="utf-8")
    newer.write_text("new", encoding="utf-8")
    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))
    os.utime(tmp_path / "a.py", (1_500_000, 1_500_000))

    # Ignored directory should be pruned
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "junk.py").write_text("", encoding="utf-8")

    rt = LocalRuntime(tmp_path)
    res = await rt.glob("**/*.py")
    assert res.paths == ("sub/new.py", "a.py", "sub/old.py")
    assert res.truncated is False

    top_only = await rt.glob("*.py")
    assert top_only.paths == ("a.py",)

    capped = await rt.glob("**/*.py", max_results=2)
    assert len(capped.paths) == 2
    assert capped.truncated is True

    with pytest.raises(ValueError, match="Invalid workspace glob"):
        await rt.glob("../**/*.py")


async def test_grep_regex_literal_glob_binary_and_files_only(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def FooBar():\n    return 'a+b'\n", encoding="utf-8"
    )
    (tmp_path / "src" / "notes.txt").write_text("foobar here\n", encoding="utf-8")
    (tmp_path / "src" / "bin.dat").write_bytes(b"foobar\x00binary")

    rt = LocalRuntime(tmp_path)

    case_ins = await rt.grep("foobar", case_sensitive=False)
    assert [(m.path, m.line_number) for m in case_ins.matches] == [
        ("src/app.py", 1),
        ("src/notes.txt", 1),
    ]

    py_only = await rt.grep("foobar", case_sensitive=False, glob="*.py")
    assert [m.path for m in py_only.matches] == ["src/app.py"]

    lit = await rt.grep("a+b", literal=True)
    assert len(lit.matches) == 1
    assert lit.matches[0].path == "src/app.py"
    assert lit.matches[0].line_number == 2

    files_only = await rt.grep("foobar", case_sensitive=False, files_only=True)
    assert [m.path for m in files_only.matches] == ["src/app.py", "src/notes.txt"]
    assert all(m.line_number is None for m in files_only.matches)

    with pytest.raises(ValueError, match="Invalid regular expression"):
        await rt.grep("[unclosed")


async def test_delete_and_move_file_safety(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("keep", encoding="utf-8")

    rt = LocalRuntime(ws)
    (ws / "a.txt").write_text("hello", encoding="utf-8")
    (ws / "dir" / "nested").mkdir(parents=True)
    (ws / "dir" / "nested" / "f.txt").write_text("x", encoding="utf-8")

    # Move file into new nested dir
    await rt.move_file("a.txt", "moved/b.txt")
    assert not (ws / "a.txt").exists()
    assert (ws / "moved/b.txt").read_text(encoding="utf-8") == "hello"

    # Overwrite protection
    (ws / "target.txt").write_text("old", encoding="utf-8")
    with pytest.raises(FileExistsError):
        await rt.move_file("moved/b.txt", "target.txt", overwrite=False)
    await rt.move_file("moved/b.txt", "target.txt", overwrite=True)
    assert (ws / "target.txt").read_text(encoding="utf-8") == "hello"

    # Reject moving dir into itself
    with pytest.raises(ValueError, match="own subtree"):
        await rt.move_file("dir", "dir/nested/sub")

    # Delete file & in-workspace symlink (target preserved)
    link = ws / "link.txt"
    link.symlink_to(ws / "target.txt")
    await rt.delete_file("link.txt")
    assert not link.exists()
    assert (ws / "target.txt").exists()

    # Escaping symlink rejected
    esc = ws / "esc.txt"
    esc.symlink_to(secret)
    with pytest.raises(PermissionError, match="escapes workspace"):
        await rt.delete_file("esc.txt")
    assert secret.exists()

    # Non-empty dir requires recursive=True
    with pytest.raises(IsADirectoryError, match="recursive=True"):
        await rt.delete_file("dir")
    await rt.delete_file("dir", recursive=True)
    assert not (ws / "dir").exists()

    # Cannot delete workspace root
    with pytest.raises(ValueError, match="workspace root"):
        await rt.delete_file(".")


async def test_allow_outside_workspace_opt_in(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    external_file = outside / "config.txt"
    external_file.write_text("v1\n", encoding="utf-8")

    strict_rt = LocalRuntime(ws)
    with pytest.raises(PermissionError, match="escapes workspace"):
        await strict_rt.read_file(str(external_file))

    open_rt = LocalRuntime(ws, allow_outside_workspace=True)
    assert await open_rt.read_file(str(external_file)) == "v1\n"
    await open_rt.write_file(str(external_file), "v2\n")
    assert external_file.read_text(encoding="utf-8") == "v2\n"

    listed = await open_rt.list_dir(str(outside))
    assert any(entry.name == "config.txt" for entry in listed.entries)

    grepped = await open_rt.grep("v2", path=str(outside))
    assert len(grepped.matches) == 1
    assert grepped.matches[0].path.endswith("config.txt")

    grepped_files = await open_rt.grep("v2", path=str(outside), files_only=True)
    assert len(grepped_files.matches) == 1
    assert grepped_files.matches[0].path.endswith("config.txt")

    await open_rt.delete_file(str(external_file))
    assert not external_file.exists()
