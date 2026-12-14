import asyncio
import os
import stat
import sys
from pathlib import Path

import pytest

from harness.runtime import LocalRuntime, Runtime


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
