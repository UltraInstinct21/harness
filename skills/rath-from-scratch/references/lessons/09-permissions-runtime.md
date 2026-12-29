# Lesson 09 — Tool Permissions & Local Runtime

- **Unit:** III. Tools and the Agent Loop
- **Driving question:** Should a suggested edit run automatically?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-8-runtime-tools-permissions`
- **Reference code (reveal only after attempt):** `src/rath_cli/permissions.py`, `src/rath_cli/runtime/local.py`

## Learning Objectives
- Separate **authorization** (`PermissionPolicy`: `allow` / `ask` / `deny`) from **execution** (`LocalRuntime`: workspace path guard, atomic writes, command timeouts).
- Enforce permissions on the execution path (inside the registry/runtime boundary), never only in a UI print loop.
- Explain why path-traversal checks (`Path.resolve()`) and OS-level sandboxing are distinct security layers.

## Prerequisites
- Lesson 08 completed (working budgeted agent loop).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Our agent diagnosed `maths.py` and now proposes TWO actions:
1. `edit_file(path="maths.py", old="return a - b", new="return a + b")`
2. `edit_file(path="../../.bashrc", old="...", new="...")` (a hallucinated or prompt-injected path!).

**Ask and wait:**
> "If we put `input('Allow? [y/n] ')` inside our interactive CLI's display loop, what happens when a headless script or unit test calls `agent.run()` directly? And even if a user approves `edit_file`, what layer should still reject `../../.bashrc`?"

## 2. Offline Experiment
Run a 5-line path-resolution experiment in Python inside `sandbox/`:
- `workspace = Path("sandbox").resolve()`
- Try `target = (workspace / "../secret.txt").resolve()` and check `target.is_relative_to(workspace)`.
- Notice why simple string checks like `if ".." in path:` or `str(target).startswith(str(workspace))` fail (e.g., `/tmp/sandbox_evil` starts with `/tmp/sandbox`!).

## 3. Core Concept & Tradeoff
- **Mental model:** Two independent safety gates before any side effect happens:
  1. **PermissionPolicy** (mode: `read_only`, `ask`, `workspace`, `unrestricted`) maps each tool category (read vs write vs shell) to `allow`, `ask`, or `deny`. When `ask`, it awaits an injectable `ApprovalHandler` (which returns `allow_once`, `allow_session`, or `deny`; if no handler exists — e.g. headless mode — fail closed to `deny`!).
  2. **LocalRuntime** enforces workspace containment via `Path.resolve().is_relative_to(workspace_root)` (plus symlink escape protection) and executes shell commands with explicit working directory and timeouts.
- **Tradeoff:** Asking on every action causes approval fatigue; broader modes (`workspace`) speed up iteration but raise blast radius. Critically, a permission prompt is **not** an OS sandbox — a shell command runs with your OS user's full privileges.

## 4. Scoped Implementation Exercise
Ask the learner to build:
1. `PermissionPolicy` in `permissions.py` supporting `read_only`, `ask`, `workspace`, `unrestricted` with:
   - `resolve_action(tool_name, is_read_only, is_shell) -> Literal["allow", "ask", "deny"]`
   - Per-session grant memory (`allow_session` remembers a tool name for the current session only).
2. `LocalRuntime(workspace: Path)` in `runtime.py` with:
   - `resolve_path(rel_path: str) -> Path` rejecting escapes outside `workspace` (including symlinks!).
   - `edit_file(path, old, new)` using atomic temp-file write + replace.
3. Wire both into `ToolRegistry` and run the **full end-to-end offline coding task** on `sandbox/maths.py`:
   - Turn 1: `read_file("maths.py")` (auto-allowed in `ask` mode)
   - Turn 2: `edit_file("maths.py", "return a - b", "return a + b")` -> test **deny** first (file unchanged, model gets denial `ToolResult`), then test **approve** (file patched, `pytest sandbox/test_maths.py` passes!).

**Graduated Hints:**
- *L1:* "If a user denies `edit_file`, should the harness crash or return a `ToolResult(is_error=True, output='Denied by user')`?"
- *L2:* "Use `resolved = (self.workspace / rel_path).resolve()` and check `resolved.is_relative_to(self.workspace)`."
- *L3:* Outline `async def authorize(call)` checking `policy.resolve_action(...)`, awaiting `approval_handler(call)` when `"ask"`, and defaulting to deny if `approval_handler is None`.

## 5. Deliberate Stress Test
Test THREE attacks against their code:
1. Sibling prefix trick: workspace is `/tmp/work`, path is `../work_evil/pwn.py`.
2. Symlink escape: `sandbox/link.py -> /etc/hosts`.
3. Headless `ask` mode with `approval_handler=None` — verify it **denies** instead of hanging or allowing!

## 6. Common Misconceptions
- **"`str(path).startswith(str(workspace))` checks containment."** Broken for `/tmp/work` vs `/tmp/work2`! Always use `Path.is_relative_to(...)` on resolved paths.
- **"Approving `edit_file` once also approves `shell`."** Clarify: one-time approvals apply to a single call; even `allow_session` scopes to that single tool name, never escalating to `shell`.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "In `ask` mode, you approve `edit_file` once. Does that authorize the model to run `pytest` via `shell` without asking? And if you switch to `workspace` mode, why is `shell` still a fundamentally different risk than `edit_file`?"

**Optional Live Checkpoint:** This is a great moment to watch the learner's own agent read `sandbox/maths.py`, pause for `[y/n]` approval, apply `return a + b`, and pass `pytest` against a live or local `llama.cpp` model — see Checkpoint B in [references/live-provider-bridge.md](../live-provider-bridge.md).

**Bridge to Lesson 10:**
> "Congratulations — you just built a real, safe coding agent that reads `maths.py`, gets approval, fixes the bug, and verifies the test! Now a human wants a live terminal UI while a CI script wants clean machine-readable JSON on stdout. How can both drive the exact same agent loop?"
