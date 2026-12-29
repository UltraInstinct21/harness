# Lesson 16 — Editor Sessions with ACP

- **Unit:** V. Extensions and Protocols
- **Driving question:** Who approves an edit in the editor?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-15-acp`
- **Reference code (reveal only after attempt):** `src/rath_cli/acp/agent.py`, `src/rath_cli/acp/mapping.py`, `src/rath_cli/acp/cli.py`

## Learning Objectives
- Contrast **MCP** (harness calls external tools) with **ACP — Agent Client Protocol** (editor drives the harness over stdio JSON-RPC).
- Translate internal `AgentEvent`s and permission prompts into ACP protocol messages (`session/update`, `session/request_permission`) while keeping **stdout strictly reserved for JSON-RPC**.
- Scope approval grants (`allow_once`, `allow_always -> allow_session`, `deny`) tightly to a **single session's `PermissionPolicy`** and fail closed on unknown replies.

## Prerequisites
- Lesson 10 (event stream separation) & Lesson 15 (stdio protocol boundaries).

## 1. Opening Problem & Prediction (Ask, Then Wait)
You open `maths.py` inside an ACP-compatible editor. The editor starts `my-agent-acp` over stdio.
1. Our agent proposes fixing `maths.py` (`edit_file`), and then adding a regression test in `test_maths.py` (also `edit_file`).
2. The editor's permission dialog shows `Allow once`, `Allow always`, `Deny`.
3. Later, you open a **second** editor session in the same workspace.

**Ask and wait:**
> "If the user clicks `Allow always` for `edit_file` in Session 1, (1) should the second `edit_file` on `test_maths.py` in Session 1 run without asking? (2) Should `shell` (`pytest`) in Session 1 run without asking? (3) Should `edit_file` in Session 2 run without asking? And (4) what happens if any debug `print()` leaks onto `stdout`?"

## 2. Offline Experiment
Trace a mock JSON-RPC conversation between an Editor and `AcpAdapter`:
- Editor -> `session/new` -> returns `session_id = "s1"` (creates isolated `AgentState` + fresh `PermissionPolicy`).
- Editor -> `session/prompt` ("Fix add(2, 3)") -> Adapter runs `agent.run()`, translates each `AgentEvent` to `session/update` notifications.
- Policy asks for `edit_file` -> Adapter sends `session/request_permission` -> Editor returns `{"outcome": "selected", "optionId": "allow_always"}` -> Adapter maps `allow_always` to `allow_session` on **Session 1's policy only**!

## 3. Core Concept & Tradeoff
- **Mental model:** Because Lesson 09 & 10 decoupled the agent loop from the terminal, adding editor support requires **zero changes to `Agent.run()`** — just an adapter layer (`HarnessAcpAgent`) that:
  1. Keeps a `dict[session_id, _AcpSession]` so every session has its own history, workspace, and `PermissionPolicy`.
  2. Maps ACP's `allow_always` conservatively to **`allow_session`** (for that tool name in that session only — never persisted across restarts or leaked to other sessions!), and maps any unrecognized/cancelled reply to **`deny`** (fail closed).
  3. Reserves `stdout` 100% for JSON-RPC frames; all logs go to `stderr` or a file.
- **Tradeoff:** Session-scoped `allow_always` reduces click fatigue during multi-file edits while limiting blast radius; reloading a saved session creates a fresh policy so old approvals never silently carry over tomorrow.

## 4. Scoped Implementation Exercise
Ask the learner to build an offline `AcpPermissionBridge` and `SessionManager` in `acp_bridge.py`:
1. `translate_permission_reply(reply: dict) -> Literal["allow_once", "allow_session", "deny"]`:
   - `"allow_once"` -> `"allow_once"`
   - `"allow_always"` -> `"allow_session"`
   - `"reject_once"`, `"reject_always"`, cancelled, missing, or unknown option -> `"deny"`.
2. `AcpSessionManager`: creates isolated sessions (`create_session(workspace, mode)`), each with its own `PermissionPolicy` instance, and translates `AgentEvent`s into JSON-RPC `session/update` dicts.

**Acceptance check (`pytest`):**
- Approving `edit_file` with `allow_always` in Session 1 auto-allows a second `edit_file` in Session 1, still asks for `shell` in Session 1, and still asks for `edit_file` in Session 2.
- An unexpected/corrupted reply `{"outcome": "selected", "optionId": "weird"}` or `{"outcome": "cancelled"}` resolves to `"deny"`.

**Graduated Hints:**
- *L1:* "What single mistake would cause Session 1's `allow_session` to leak into Session 2?"
- *L2:* "Instantiate a fresh `PermissionPolicy` per session object — never share one global policy across sessions! And use an explicit `if/elif` whitelist with `else: return 'deny'`."
- *L3:* Outline `translate_permission_reply` and `@dataclass class AcpSession: session_id, workspace, policy, history`.

## 5. Deliberate Stress Test
Simulate **Session Reload** (reloading Session 1 from its saved JSONL file after an editor restart):
Verify that reloading restores the *conversation messages* while constructing a **brand-new `PermissionPolicy`**, so previous `allow_session` grants are NOT silently resurrected!

## 6. Common Misconceptions
- **"MCP and ACP are the same protocol."** Clarify: MCP connects an agent *downward* to tools/data sources; ACP connects an editor/client *upward* to an agent harness.
- **"An unknown permission option should fall back to allow once."** Never! Security boundaries always fail closed (`deny`).

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "In `ask` mode over ACP, you click `Allow always` on `edit_file`. Can the agent now run `pytest` via `shell` without asking — and what happens if you close and reload the session?"

**Bridge to Lesson 17:**
> "Now suppose the model asks to read BOTH `maths.py` (80ms) and `test_maths.py` (30ms) in the same turn. Running them sequentially wastes 110ms when they don't touch each other. When IS it safe to run tool calls in parallel — and when would parallelizing them cause a nasty race condition?"
