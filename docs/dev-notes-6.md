# Dev Notes 6 — Local Execution Runtime, Coding Tools & Permission Policy

Building on [Dev Notes 5](./dev-notes-5.md), Stage 6 transforms the general tool-calling agent into a local coding agent by introducing a swappable `Runtime` protocol, `LocalRuntime`, four built-in coding tools (`read_file`, `write_file`, `edit_file`, `shell`), head/tail output truncation with optional spillover storage, and a configurable permission policy layer.

## Goal of This Milestone

Give the agent reliable, bounded local filesystem and shell capabilities behind a clean `Runtime` abstraction and explicit execution policies—tested thoroughly against temporary workspaces.

## What's Done

### 1. `Runtime` Protocol & `LocalRuntime` (`src/harness/runtime/base.py`, `local.py`)
- Defined `@runtime_checkable class Runtime(Protocol)` (`workspace_root`, `read_file`, `write_file`, `execute`) and immutable `CommandResult` (`exit_code`, `stdout`, `stderr`, `timed_out`).
- Implemented `LocalRuntime`:
  - **Workspace boundary enforcement**: Resolves paths via `Path.resolve()` + `Path.is_relative_to(workspace_root)` to block `..` traversal, out-of-workspace absolute paths, and symlink escapes.
  - **Safe text reading**: Offloads I/O via `asyncio.to_thread`, enforces `max_file_bytes`, sniffs the first 8 KiB for NUL bytes to reject binary files, and decodes UTF-8 strictly.
  - **Atomic file writes**: Writes to a `tempfile.NamedTemporaryFile` in the target's parent directory, `fsync`s, preserves existing POSIX mode (`stat.S_IMODE`) when overwriting, atomically swaps via `os.replace`, and cleans up orphaned temp files in `finally`.
  - **Async shell execution**: Runs commands with `asyncio.create_subprocess_shell(..., start_new_session=True)` so `os.killpg` cleanly terminates the shell and all grandchild processes on timeout or `asyncio.CancelledError`, while draining stdout/stderr via `proc.communicate()` and capping output bytes.

### 2. Built-in Coding Tools & Output Management (`src/harness/tools/builtin.py`)
- **`read_file`**: 1-based line numbers, optional `start_line`/`end_line` slicing, empty-file handling, and range validation.
- **`write_file`**: Atomic creation/overwrite with optional `create_parents`.
- **`edit_file`**: Exact search-and-replace rejecting missing or ambiguous matches (unless `replace_all=True`), adapting LF arguments to CRLF files to preserve original line endings, and returning a `difflib.unified_diff` summary.
- **`shell`**: Runs workspace commands with configurable `cwd` and `timeout`, returning formatted exit code, stdout, stderr, and timeout status.
- **`truncate_head_tail`**: Keeps ~60% head and ~40% tail of oversized outputs with a clear omitted-character marker, and optionally saves full untruncated output to `spill_dir`.

### 3. Permission Policy Layer (`src/harness/permissions.py`)
- Implemented `PermissionPolicy` with four modes: `read_only` (denies writes and `shell`), `ask`, `workspace` (allows workspace file tools, asks for `shell`), and `unrestricted`.
- Supports per-tool `tool_overrides`, sync/async `approval_handler`, and `allow_once` / `allow_session` / `deny` outcomes.
- Enforces safe headless execution: never blocks when approval is required with `approval_handler=None`, returning a clear denial instead.
- Integrated into `ToolRegistry.execute(...)`, `Agent.__init__(..., permission_policy=...)`, and `src/harness/cli.py` (configurable via `PERMISSION_MODE` with an interactive `[y]es once / [s]ession / [n]o` prompt).

### 4. Tests (`tests/test_runtime.py`, `test_builtin_tools.py`, `test_permissions.py`, `237 passed`)
- Added 19 tests covering atomic writes, permission preservation, binary/UTF-8/size errors, `..` and symlink traversal, process-group timeout and cancellation cleanup, `read_file`/`write_file`/`edit_file`/`shell` edge cases, CRLF preservation, `spill_dir`, all permission modes, headless non-blocking denial, and an end-to-end coding agent run.

## Key Takeaways

- **Path validation != shell sandboxing**: `resolve_path` protects file tools from escaping the workspace, while a local shell runs with the current OS user's permissions. Permission modes are execution policies, not strong security boundaries, which is why `read_only` explicitly disables `shell`.
- **Process groups prevent orphan leaks**: Spawning subprocesses with `start_new_session=True` and killing with `os.killpg` ensures background child processes die together with their parent shell on timeout or cancellation.
- **Same-directory atomic writes**: Placing the temp file inside `target.parent` guarantees the same filesystem so `os.replace` is atomic and preserves file integrity even on crash.

## Next Steps

- Stage 7: Polish the CLI with Typer, Rich terminal rendering, Prompt Toolkit interactive input, structured flags (`--model`, `--provider`, `--permission-mode`, `--workspace`), and first-class headless/non-interactive execution (`--prompt` / stdin + exit codes).
